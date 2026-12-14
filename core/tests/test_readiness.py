# Copyright (C) 2026 David L. F. Gaden.
"""Engineering controls at the public inspection and execution boundary."""
from contextlib import redirect_stdout
from io import StringIO
import json
import ntpath
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest import mock

from schemaxis_core import Fault, Session, assess, check, compare, plan, register, run
from schemaxis_core.command import Command
from schemaxis_core.__main__ import main
from schemaxis_core.session import record_path
from test_core import Folder, echo, kept, parameters, series, stage, workflow


class Licensed(Command):
    """A site adaptor with an operation-specific availability check."""
    version = 'test.licensed/1'

    def readiness(self, document, cache):
        return {**self.locate(document), 'licence': document['command'][1]}


class Inspection(Folder):
    def test_document_load_errors_keep_the_requested_check_shape(self):
        path = Path(self.path('bad.json'))
        path.write_text('{')
        with redirect_stdout(StringIO()) as plain:
            self.assertEqual(main(['check', str(path)]), 1)
        with redirect_stdout(StringIO()) as detailed:
            self.assertEqual(main(['check', str(path), '--report']), 1)
        report = json.loads(detailed.getvalue())
        self.assertEqual(report['problems'], json.loads(plain.getvalue()))
        self.assertEqual(report['problems'][0]['code'], 'INVALID_JSON')
        self.assertIsNone(report['states'])

    def test_run_paths_use_portable_separators(self):
        with mock.patch('schemaxis_core.session.os', path=ntpath, sep=ntpath.sep):
            self.assertEqual(record_path(r'C:\run\outputs\x\a.txt', r'C:\run'), 'outputs/x/a.txt')

    def test_licence_facts_are_not_inferred_from_discovery(self):
        register(Licensed())
        one = stage('one', ['echo', 'available'])
        template = workflow(one)
        self.assertEqual(assess(template)['applications']['one']['licence'], 'unknown')
        one['document']['version'] = Licensed.version
        self.assertEqual(assess(template)['applications']['one']['licence'], 'available')
        one['document']['command'][1] = 'unavailable'
        self.assertEqual(check(template)[0]['code'], 'LICENCE_UNAVAILABLE')
        self.assertEqual(check(template, readiness=False), [])
        with self.assertRaisesRegex(Fault, 'LICENCE_UNAVAILABLE'):
            run(template, folder=self.path('run'))
        self.assertFalse(os.path.exists(self.path('run')))

    def test_check_never_executes_the_authored_command(self):
        template = workflow(stage('one', [sys.executable, '-c', 'raise SystemExit(7)']))
        with mock.patch('subprocess.Popen', side_effect=AssertionError('executed command')):
            self.assertEqual(check(template), [])
        self.assertIsNone(assess(template)['resources']['projection']['seconds'])

    def test_a_disconnected_axis_is_visible_without_rejecting_constants(self):
        template = workflow(echo('a', 'text(x + y + z)'), settings={'x': 1, 'y': 2, 'z': 3, 'spare': 9})
        values = parameters(x=series(1, 2, 1, sync='row'), y=series(3, 4, 3, sync='row'), z=series(5, 6), spare=8)
        full = run(template, values, self.path('six'))
        self.assertEqual(len(full['states']), 6)
        self.assertEqual(full['states'][0], full['states'][2])
        self.assertNotEqual(full['states'][0], full['states'][3])
        self.assertEqual(full['plan']['warnings'], [])
        template['stages'] = [echo('a', 'text(x + y)')]
        report = assess(template, values, readiness=False)
        self.assertEqual((report['problems'], report['states']), ([], 3))
        self.assertIn('/settings/z', report['warnings'][0])
        self.assertEqual(plan(template, values).to_dict()['warnings'], report['warnings'])
        with self.assertLogs('schemaxis', 'WARNING'):
            reduced = run(template, values, self.path('three'))
        self.assertIn(report['warnings'][0], reduced['summary']['warnings'])
        self.assertEqual(len(reduced['states']), 3)

    def test_execution_layers_and_copy_choice(self):
        site = Path(self.path('site.json'))
        site.write_text(json.dumps({'execution': {'timeoutSeconds': 2, 'maxWorkers': 2},
                                    'adaptors': {Command.version: {'timeoutSeconds': 3, 'copyOutputs': True}}}))
        template = workflow(echo('a', "'ok'"))
        with mock.patch.dict(os.environ, SCHEMAXIS_EXECUTION=str(site)):
            self.assertEqual(plan(template).stages[0].execution['timeoutSeconds'], 3)
            template['execution'] = {'timeoutSeconds': 4}
            self.assertEqual(plan(template).stages[0].execution['timeoutSeconds'], 4)
            template['stages'][0]['execution'] = {'timeoutSeconds': 5}
            values = {**parameters(), 'execution': {'timeoutSeconds': 6}}
            self.assertEqual(plan(template).stages[0].execution['timeoutSeconds'], 5)
            result = run(template, values, folder=self.path('run'))
        self.assertEqual(result['plan']['execution']['a']['timeoutSeconds'], 6)
        output = next(iter(result['jobs'].values()))['outputs']['out']
        self.assertFalse(os.path.samefile(self.path('run', output['published']), self.path('run', output['path'])))

    def test_nested_series_warns_when_its_last_consumer_is_removed(self):
        pointers = [{'$document': '/settings/config/0/' + name} for name in ('height', 'w~1x')]
        task = stage('read', ['echo', *pointers])
        template = workflow(task, settings={'config': [{'height': series(5, 7, 5), 'w/x': series(2, 3, 2)}]})
        self.assertEqual(plan(template).states, 9)
        self.assertEqual(assess(template)['warnings'], [])
        task['document']['command'].pop()
        report = assess(template)
        self.assertEqual(report['states'], 3)
        self.assertIn('/settings/config/0/w~1x', report['warnings'][0])
        with self.assertLogs('schemaxis', 'WARNING'):
            self.assertEqual(run(template, folder=self.path('nested'))['summary']['warnings'], report['warnings'])

    def test_check_resolves_distinct_swept_programs_without_launching_them(self):
        task = stage('call', [series('echo', 'printf', 'echo'), 'example'], stdout='x',
                     outputs={'out': {'path': 'x', 'type': 'text'}})
        template = workflow(task)
        with mock.patch('subprocess.Popen', side_effect=AssertionError('executed command')):
            with mock.patch('shutil.which', wraps=shutil.which) as which:
                report = assess(template)
                self.assertEqual(which.call_count, 2)
        self.assertEqual(set(report['applications']['call']['programs']), {'echo', 'printf'})
        result = run(template, folder=self.path('commands'))
        self.assertEqual(result['applications'], report['applications'])
        self.assertEqual([self.output(result, i, 'call') for i in range(3)], ['example\n', 'example', 'example\n'])
        task['document']['command'][0] = series('echo', 'missing-command-schemaxis')
        self.assertEqual(check(template, readiness=False), [])
        self.assertEqual(check(template)[0]['code'], 'APPLICATION_NOT_FOUND')
        with self.assertRaisesRegex(Fault, 'APPLICATION_NOT_FOUND'):
            run(template, folder=self.path('missing'))
        self.assertFalse(os.path.exists(self.path('missing')))

    def test_estimate_warns_and_only_measured_excess_stops_remaining_states(self):
        task = echo('a', 'text(x)')
        task['execution'] = {'estimatedOutputMB': 5}
        template = workflow(task, settings={'x': series(11, 22, 33)}, execution={'maxOutputMB': 1})
        self.assertIn('outputMB', assess(template)['warnings'][0])
        self.assertEqual(run(template, folder=self.path('fits'))['summary']['run'], 3)
        template['execution']['maxOutputMB'] = 0.000005
        with self.assertRaisesRegex(Fault, 'RESOURCE_LIMIT'):
            run(template, folder=self.path('excess'))
        record = json.loads(self.read('excess', 'run.json'))
        self.assertEqual((record['status'], record['summary']['run']), ('failed', 1))
        self.assertAlmostEqual(record['projection']['outputMB'] * (1 << 20), 9)
        self.assertIn('outputMB', record['fault']['observed']['projection']['exceeded'])

    def test_job_timeout_stops_a_stubborn_command_and_a_worker_without_poisoning_the_session(self):
        script = 'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)'
        for task in (stage('command', [sys.executable, '-c', script]), kept('worker', 'too slow', sleep=30)):
            with self.subTest(task=task['id']), Session() as session:
                template = workflow(task, execution={'timeoutSeconds': 0.25})
                with self.assertRaisesRegex(Fault, 'JOB_TIMEOUT'):
                    session.run(template, folder=self.path(task['id']))
                saved = json.loads(self.read(task['id'], 'run.json'))
                self.assertEqual((saved['status'], saved['fault']['code']), ('failed', 'JOB_TIMEOUT'))
                self.assertFalse(session.workers)
                good = session.run(workflow(kept('next', 'ok')), folder=self.path(task['id'] + '-next'))
                self.assertEqual(self.output(good, 0, 'next'), 'ok\n')

    def test_ranks_are_reserved_before_launch(self):
        task = stage('one', ['true'])
        task['execution'] = {'ranks': 2}
        self.assertEqual(check(workflow(task))[0]['code'], 'PARALLEL_UNSUPPORTED')
        task['execution'] = {'ranks': 1.5}
        self.assertEqual(check(workflow(task))[0]['code'], 'INVALID_EXECUTION')

    def test_compare_detects_a_lost_publication_even_when_the_job_file_is_intact(self):
        template = workflow(echo('a', 'text(x)'), settings={'x': series(1, 2)})
        full = run(template, folder=self.path('both'))
        other = run(template, folder=self.path('other'))
        self.assertEqual(compare(full, other), [])
        other['states'][1]['a'] = dict(other['states'][0]['a'])
        self.assertEqual(compare(full, other), [{'stage': 'a', 'output': 'out', 'states': [1, 1]}])
        del other['states'][1]
        self.assertTrue(compare(full, other))

    def test_a_template_series_and_a_named_sweep_cannot_disappear_silently(self):
        template = workflow(echo('a', "'fixed'"), settings={'z': series(1, 2), 'unused': 9},
                            sweeps=[{'name': 'direction', 'values': [1, 2, 3]}])
        checked = plan(template)
        self.assertEqual((checked.states, len(checked.warnings)), (1, 2))
        self.assertIn('/settings/z', checked.warnings[0])
        self.assertIn('direction', checked.warnings[1])
