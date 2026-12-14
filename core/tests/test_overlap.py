# Copyright (C) 2026 David L. F. Gaden.
"""Overlapping runs in a single session, including jobs held inside real processes."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import threading
import time
from unittest import mock

from schemaxis_core import Fault, Session
from test_core import Folder, kept, stage, workflow

HOLD = """from pathlib import Path
import os, sys, time
prefix = sys.argv[1] if len(sys.argv) > 1 else ''
Path('../../' + prefix + 'ready').write_text(str(os.getpid()))
deadline = time.monotonic() + 8
while not Path('../../' + prefix + 'go').exists():
    if time.monotonic() > deadline:
        raise TimeoutError('test gate was not released')
    time.sleep(0.01)
print('ready')
"""
COMMAND = workflow(stage('gate', [sys.executable, '-c', HOLD], stdout='out.txt',
                         outputs={'out': {'path': 'out.txt', 'type': 'string', 'value': 'text'}}),
                   stage('again', ['printf', '%s', {'$expr': 'stages.gate.out'}], stdout='out.txt',
                         outputs={'out': {'path': 'out.txt', 'type': 'text'}}))


class Overlap(Folder):
    def setUp(self):
        super().setUp()
        self.session = Session()
        self.pool = ThreadPoolExecutor(3)
        self.addCleanup(self.session.close)
        self.addCleanup(self.pool.shutdown)
        self.root = Path(self.folder)

    def held(self, owner, name, template=COMMAND):
        """Require proof of a running child before starting the next operation."""
        future = self.pool.submit(owner.run, template, folder=self.root / name)
        ready = self.root / name / 'ready'
        deadline = time.monotonic() + 10
        while not ready.exists() or not ready.read_text():
            if future.done():
                self.fail(future.result())
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.assertEqual(self.record(name)['status'], 'running')
        return future

    def record(self, name):
        return json.loads(self.read(name, 'run.json'))

    def finish(self, name, future):
        (self.root / name / 'go').touch()
        result = future.result(timeout=10)
        record = self.record(name)
        self.assertEqual(record['status'], 'complete')
        self.assertEqual(record['activeJobs'], [])
        self.assertEqual(result, {**record, 'folder': self.path(name)})
        return record

    def active(self, name, expected):
        """Read whole snapshots until the held jobs are visible, independently of the clock stamp."""
        deadline = time.monotonic() + 5
        while True:
            record = self.record(name)
            self.assertEqual(record['status'], 'running')
            stages = {job['id']: job['stage'] for job in record['plan']['jobs']}
            self.assertFalse(set(record['activeJobs']) & record['jobs'].keys())
            if [stages[key] for key in record['activeJobs']] == expected:
                return record
            self.assertLess(time.monotonic(), deadline, record)
            time.sleep(0.01)

    def test_active_siblings_and_a_separate_run(self):
        siblings = workflow(COMMAND['stages'][0], stage('other', [sys.executable, '-c', HOLD, 'other-']),
                            execution={'maxWorkers': 2, 'cpus': 2})
        one = self.held(self.session, 'one', siblings)
        self.active('one', ['gate', 'other'])
        two = self.held(self.session, 'two', workflow(kept('separate', 'held', gate=True)))
        self.active('two', ['separate'])
        (self.root / 'one' / 'other-go').touch()
        partial = self.active('one', ['gate'])
        self.assertEqual(partial['summary']['run'], 1)
        self.assertEqual([job['stage'] for job in partial['jobs'].values()], ['other'])
        self.finish('one', one)
        self.active('two', ['separate'])
        self.finish('two', two)

    def test_throttled_update_shows_a_long_job_after_short_jobs_without_a_heartbeat(self):
        dump, snapshots = json.dump, []

        def observe(record, handle, **kwargs):
            if not snapshots:
                time.sleep(0.02)
            snapshots.append((record['status'], record['activeJobs']))
            dump(record, handle, **kwargs)

        quick = [stage(f'quick{i}', ['echo', str(i)]) for i in range(8)]
        template = workflow(*quick, COMMAND['stages'][0], execution={'maxWorkers': 1})
        with mock.patch('schemaxis_core.session.json.dump', observe):
            future = self.held(self.session, 'run', template)
            record = self.active('run', ['gate'])
            self.assertEqual(record['summary']['run'], len(quick))
            self.assertLess(len(snapshots), len(quick))
            count = len(snapshots)
            time.sleep(0.1)
            self.assertEqual(len(snapshots), count)
            self.finish('run', future)
            self.assertEqual(snapshots[-1], ('complete', []))

    def test_identical_commands_do_their_own_work_in_each_folder(self):
        one = self.held(self.session, 'one')
        two = self.held(self.session, 'two')
        with self.assertRaisesRegex(Fault, 'RUN_FOLDER_IN_USE'):
            self.session.run(COMMAND, folder=self.path('one'))
        files = []
        for name, future in [('one', one), ('two', two)]:
            record = self.finish(name, future)
            self.assertEqual([record['summary'][key] for key in ('jobs', 'run', 'linked', 'starts')], [2, 2, 0, 2])
            path = self.root / name / record['states'][0]['again']['out']
            self.assertEqual(path.read_text(), 'ready')
            files.append(path)
        self.assertFalse(files[0].samefile(files[1]))

    def test_cancel_one_preserves_the_other_and_an_early_stop_is_local(self):
        handle = self.session.new_run()
        one = self.held(handle, 'one')
        two = self.held(self.session, 'two')
        with self.assertRaisesRegex(Fault, 'MULTIPLE_RUNS'):
            self.session.stop()
        handle.stop()
        with self.assertRaisesRegex(Fault, 'RUN_STOPPED'):
            one.result(timeout=10)
        self.assertEqual(self.record('one')['status'], 'stopped')
        self.assertEqual(self.record('one')['activeJobs'], [])
        self.finish('two', two)
        for name, owner in [('handle', self.session.new_run()), ('session', self.session)]:
            owner.stop()
            with self.assertRaisesRegex(Fault, 'RUN_STOPPED'):
                owner.run(COMMAND, folder=self.path(name))
            self.assertEqual(self.record(name)['summary']['starts'], 0)
        with self.assertRaisesRegex(Fault, 'RUN_ALREADY_STARTED'):
            handle.run(COMMAND, folder=self.path('again'))
        self.finish('last', self.held(self.session, 'last'))

    def test_late_stop_does_not_reach_the_next_user_of_a_worker(self):
        old = self.session.new_run()
        selected, resume = threading.Event(), threading.Event()
        stop = old.stop

        def delayed():
            selected.set()
            self.assertTrue(resume.wait(10))
            stop()

        first = self.held(old, 'first', workflow(kept('a', 'first', gate=True)))
        with mock.patch.object(old, 'stop', delayed):
            pending = self.pool.submit(self.session.stop)
            self.assertTrue(selected.wait(10))
            self.finish('first', first)
            second = self.held(self.session, 'second', workflow(kept('a', 'second', gate=True)))
            self.assertEqual(self.read('first', 'ready'), self.read('second', 'ready'))
            resume.set()
            pending.result(timeout=10)
        old.stop()
        self.assertEqual(self.finish('second', second)['summary']['starts'], 0)

    def test_overlapping_workers_return_one_idle_process_and_close_drains_it(self):
        one = self.held(self.session, 'one', workflow(kept('a', 'one', gate=True)))
        two = self.held(self.session, 'two', workflow(kept('a', 'two', gate=True)))
        self.assertNotEqual(self.read('one', 'ready'), self.read('two', 'ready'))
        for name, future in [('one', one), ('two', two)]:
            self.assertEqual(self.finish(name, future)['summary']['starts'], 1)
            log, = (self.root / name / 'jobs').glob('*.log')
            self.assertEqual(log.read_text().strip(), name)
        worker, = self.session.workers.values()
        self.assertEqual(worker.process.pid, int(self.read('one', 'ready')))
        with self.assertRaises(ProcessLookupError):
            os.kill(int(self.read('two', 'ready')), 0)
        third = self.held(self.session, 'three', workflow(kept('a', 'three', gate=True)))
        closing = self.pool.submit(self.session.close)
        deadline = time.monotonic() + 10
        while not self.session._closed:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.assertFalse(closing.done())
        with self.assertRaisesRegex(Fault, 'SESSION_CLOSED'):
            self.session.run(COMMAND, folder=self.path('too_late'))
        self.assertEqual(self.finish('three', third)['summary']['starts'], 0)
        closing.result(timeout=10)
        self.assertEqual(worker.process.poll(), 0)
        self.assertEqual(self.session.workers, {})

    def test_worker_failure_cannot_discard_the_other_runs_application(self):
        waiting = self.held(self.session, 'held', workflow(kept('a', 'kept', gate=True)))
        with self.assertRaisesRegex(Fault, 'JOB_FAILED'):
            self.session.run(workflow(kept('a', 'bad', fail=True)), folder=self.path('bad'))
        self.assertEqual(self.record('bad')['status'], 'failed')
        self.assertEqual(self.record('bad')['activeJobs'], [])
        self.finish('held', waiting)
        result = self.session.run(workflow(kept('a', 'later')), folder=self.path('later'))
        self.assertEqual(result['summary']['starts'], 0)
        self.assertEqual(self.output(result, 0, 'a'), 'later\n')

    def test_memory_pressure_and_stop_are_local_to_their_own_workers(self):
        handle = self.session.new_run()
        small = workflow(kept('a', 'first'), kept('b', 'second', 'test.other/1'), kept('c', 'last'),
                         execution={'maxWorkers': 1, 'memoryMB': 1})
        with mock.patch('schemaxis_core.session.swapped', return_value=0):
            waiting = self.held(handle, 'held', workflow(kept('a', 'held', gate=True)))
            with self.assertLogs('schemaxis', 'WARNING'):
                tight = self.session.run(small, folder=self.path('tight'))
            self.assertEqual(tight['summary']['starts'], 3)
            self.assertIn('memory budget of 1 MB', tight['summary']['warnings'][0])
            self.assertFalse(waiting.done())
            handle.stop()
            with self.assertRaisesRegex(Fault, 'RUN_STOPPED'):
                waiting.result(timeout=10)
            self.assertEqual(self.record('held')['summary']['warnings'], [])
            later = self.session.run(workflow(kept('a', 'next')), folder=self.path('later'))
            self.assertEqual(later['summary']['starts'], 0)

    def test_idle_application_is_available_to_other_runs_until_memory_is_short(self):
        template = workflow(kept('a', 'warm', holdMB=16))
        self.session.run(template, folder=self.path('warm'))
        worker, = self.session.workers.values()
        command = self.held(self.session, 'command')
        again = self.session.run(template, folder=self.path('again'))
        self.assertEqual(again['summary']['starts'], 0)
        self.finish('command', command)
        small = workflow(stage('print', ['echo', 'hello']), execution={'memoryMB': 1})
        self.session.run(small, folder=self.path('tight'))
        self.assertEqual(worker.process.poll(), 0)
        self.assertEqual(self.session.workers, {})
