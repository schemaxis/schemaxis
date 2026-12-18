# Copyright (C) 2026 David L. F. Gaden.
"""Layer 2, execution: a session runs plans, each run doing no work twice.

Guarantees (design 5.5): results equal those of running every job on its own;
inputs are bound by content when a job starts; a job is identified by what
goes into it and is run once in a run, its outputs linked wherever else that
run needs them; every output's name says what it is. Policies, which change speed only: an
application stays open across jobs (5), and independent jobs run at the same
time within the workflow's `execution` budget (7).
"""
from concurrent import futures
from contextlib import contextmanager
import fnmatch
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from . import adaptors as registry
from . import expr
from .adaptors import file_digest, leaves
from .faults import Fault
from .lookup import Context, realise
from .naming import COMPANION, METADATA, named
from .planning import Plan, digest
from .resources import preflight, projection
from .workers import Worker, WorkerFailure, interrupt

RECORD = 'schemaxis.run/1'
MB = 1 << 20
log = logging.getLogger('schemaxis')    # warnings as they happen; a retry at debug level


def record_path(path, folder):
    """Store run-relative paths using the same separators on every host."""
    return os.path.relpath(path, folder).replace(os.sep, '/')


def swapped():
    """Bytes this machine has moved to and from swap since it started, where that can be read."""
    try:
        with open('/proc/vmstat', encoding='ascii') as handle:
            counts = dict(line.split() for line in handle)
        return (int(counts['pswpin']) + int(counts['pswpout'])) * os.sysconf('SC_PAGE_SIZE')
    except (OSError, KeyError, ValueError):
        return 0


def size(path):
    if os.path.isdir(path):
        return sum(os.path.getsize(os.path.join(folder, name)) for folder, _, names in os.walk(path) for name in names)
    return os.path.getsize(path)


def link(source, target, copy=False):
    """Make `target` hold the same data as `source`: by hard link where the storage can make
    one, by copy where it cannot or where a copy is asked for. Gives the bytes it copied
    where a link was wanted."""
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if os.path.isdir(source):
        copied = 0
        for path, empty in leaves(source):
            destination = os.path.join(target, os.path.relpath(path, source))
            if empty:
                os.makedirs(destination, exist_ok=True)
            else:
                copied += link(path, destination, copy)
        return copied
    if not copy:
        try:
            return os.link(source, target) or 0
        except OSError:
            pass
    shutil.copy2(source, target)
    return 0 if copy else os.path.getsize(target)


def stamp(path):
    """The size and time of change of each file and empty folder."""
    paths = [name for name, _ in leaves(path)] if os.path.isdir(path) else [path]
    return [(name, status.st_size, status.st_mtime_ns) for name in sorted(paths) for status in [os.stat(name)]]


def rewritten(name, patterns):
    """Whether a file handed to a job is one its operation is declared to change: named
    itself or lying under a named folder, or everything where the declaration is `true`."""
    parts = name.split(os.sep)
    return patterns is True or any(fnmatch.fnmatchcase(os.sep.join(parts[:depth]), pattern)
                                   for pattern in patterns for depth in range(1, len(parts) + 1))


def inside(folder, path, location):
    full = os.path.normpath(os.path.join(folder, str(path)))
    if not full.startswith(folder + os.sep):
        raise Fault('INVALID_PATH', f'{path!r} is not a path inside the job folder', location)
    return full


class Session:
    """Own idle applications and lend each exclusively to one run at a time."""

    def __init__(self, adaptors=None, *, worker_environment=None):
        self.adaptors = adaptors
        self._worker_environment = dict(worker_environment or {})  # Host overrides for this session only.
        self.workers = {}       # (program, flags, inside file) -> idle application
        self.scratch = None     # separate logs for every application process
        self._condition = threading.Condition()
        self._active = set()
        self._closed = self._stop_next = False

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        self.close()

    def close(self):
        """Prevent new starts and wait for active runs before closing their applications."""
        with self._condition:
            self._closed = True
            self._condition.wait_for(lambda: not self._active)
            for worker in self.workers.values():
                worker.close()
            self.workers.clear()
            if self.scratch:
                shutil.rmtree(self.scratch, ignore_errors=True)
                self.scratch = None

    def new_run(self):
        """A handle for one run. Call its run method once, and stop it even before it starts."""
        return _Run(self)

    def run(self, template, parameters=None, folder='run', readiness=True, base=None):
        """Check, plan and run in a folder of its own. Independent calls may overlap."""
        return self.new_run().run(template, parameters, folder, readiness, base)

    def stop(self):
        """Stop the sole active run or, when idle, the next one to start."""
        with self._condition:
            if not self._active:
                self._stop_next = True
                return
            if len(self._active) > 1:
                raise Fault('MULTIPLE_RUNS', 'stop a specific run using its handle')
            run, = self._active
        run.stop()

    def _begin(self, run):
        with self._condition:
            if self._closed:
                raise Fault('SESSION_CLOSED', 'this session is closed')
            if run.used:
                raise Fault('RUN_ALREADY_STARTED', 'each run handle can be used only once')
            run.used = True
            if self._stop_next:
                run.stopping.set()
                self._stop_next = False
            self._active.add(run)

    def _checkout(self, keys):
        """Transfer ownership of just the applications this plan uses."""
        with self._condition:
            return {key: self.workers.pop(key) for key in set(keys) if key in self.workers}

    def _log(self):
        """An independent log even when the same stage runs in two processes."""
        with self._condition:
            self.scratch = self.scratch or tempfile.mkdtemp(prefix='schemaxis-')
            with tempfile.NamedTemporaryFile(dir=self.scratch, delete=False) as handle:
                return handle.name

    def _keep(self, workers, interrupted=()):
        """Return workers under the session lock, keeping one healthy process per key."""
        for key, worker in workers.items():
            if key in self.workers or worker.process in interrupted:
                worker.close()
            else:
                self.workers[key] = worker
        workers.clear()

    @contextmanager
    def _spare(self, available):
        """Only under memory pressure, borrow the idle pool for the duration of reclaim."""
        with self._condition:
            spare = {}
            if sum(worker.memory for worker in self.workers.values()) > available:
                spare, self.workers = self.workers, {}
        try:
            yield spare
        finally:
            if spare:
                with self._condition:
                    self._keep(spare)

    def _end(self, run):
        with self._condition:
            self._keep(run.workers, run.interrupted)
            self._active.remove(run)
            self._condition.notify_all()


class _Run:
    """A one-shot execution with its own scheduler, budget, inputs, results and cancellation."""

    def __init__(self, session):
        self.session, self.adaptors = session, session.adaptors
        self.used = False
        self.workers = {}
        self.lock = threading.Lock()
        self.reading = threading.Lock()     # one job at a time reads an outside file for its content
        self.stopping = threading.Event()
        self.working = set()                # processes currently doing a job
        self.interrupted = set()            # processes signalled while doing a job

    def stop(self):
        """Stop only this run. A request before run() is remembered, one after it is harmless."""
        with self.lock:
            self.stopping.set()
            for process in self.working:
                self.interrupt(process)

    def interrupt(self, process):
        """Signal the job together with the processes it started."""
        self.interrupted.add(process)
        interrupt(process)

    def expire(self, process, expired):
        """Stop the job only while it still owns this process."""
        with self.lock:
            if process in self.working:
                expired.set()
                self.interrupt(process)

    @contextmanager
    def active(self, process, stage, deadline):
        """Cover startup and execution. Join the timer before returning a reusable worker."""
        expired = threading.Event()
        timer = None
        with self.lock:
            self.working.add(process)
            if self.stopping.is_set():
                self.interrupt(process)
        if deadline is not None:
            timer = threading.Timer(max(0, deadline - time.monotonic()), self.expire, (process, expired))
            timer.start()
        try:
            yield
        finally:
            with self.lock:
                self.working.discard(process)
            if timer:
                timer.cancel()
                timer.join()
            if expired.is_set():
                raise Fault('JOB_TIMEOUT', 'This job exceeded its time limit. Review the job log or increase '
                            'timeoutSeconds.', f'/stages/{stage.index}/execution', stage=stage.id,
                            timeoutSeconds=stage.execution['timeoutSeconds']) from None

    def run(self, template, parameters=None, folder='run', readiness=True, base=None):
        """Run once, returning the record and leaving run.json in the run folder."""
        self.session._begin(self)
        try:
            return self.work(template, parameters, folder, readiness, base)
        finally:
            self.session._end(self)

    def work(self, template, parameters, folder, readiness, base):
        plan = Plan(template, parameters, self.adaptors)
        if plan.problems:
            raise plan.problems[0]
        self.applications = ready(plan) if readiness else {}
        resources, notices = preflight(plan, folder) if readiness else (None, [])
        self.measured = None
        self.keys = {stage.index: self.key(stage) for stage in plan.stages}
        folder, base = os.path.abspath(folder), os.path.abspath(base or os.getcwd())
        plan = self.learn(plan, {}, base)
        if os.path.isdir(folder) and os.listdir(folder):
            raise Fault('RUN_FOLDER_IN_USE', f'{folder} already holds files; choose a new folder', '')
        try:
            os.makedirs(os.path.join(folder, 'jobs'))
        except FileExistsError:
            raise Fault('RUN_FOLDER_IN_USE', f'{folder} already holds files; choose a new folder', '') from None
        self.workers = self.session._checkout(self.keys.values())
        started, swap, results, failure = time.monotonic(), swapped(), {}, None
        waiting, running, limits = dict(plan.jobs), {}, plan.budget
        if resources and resources['available']['memoryMB'] is not None:
            limits['memoryMB'] = min(limits['memoryMB'] or float('inf'), resources['available']['memoryMB'])
        self.warnings, self.closed, self.reopened = [], {}, []
        self.peaks, self.reclaims = {}, []
        for warning in [*plan.warnings, *notices]:
            self.warn(warning)
        self.copied = []        # bytes copied each time a link was wanted and the storage made none
        self.finished = {}      # what went into a job of this run -> its result, or an Event while it runs
        self.shared = {}        # within one stage, shared output identity -> producing job and its outputs
        self.bound = {}         # a file outside the run -> its stamp and content when this run read it
        self.read = {}          # a stored file, its size and time of change -> its content, read once in a run
        self.memory = ('the memory budget' if 'memoryMB' in plan.document.get('execution', {})
                       else "this machine's memory") + f' of {limits["memoryMB"] or 0:,.0f} MB'

        def keep(status, fault=None):
            """Write the record, whole or not at all; gives it, the moment and what writing cost."""
            began = time.monotonic()
            record = {
                'version': RECORD, 'status': status, 'written': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'template': template, 'parameters': parameters, 'plan': plan.to_dict(), 'applications': self.applications,
                'resources': resources, 'projection': self.measured, 'memoryActions': self.reclaims,
                'activeJobs': [job.id for future, job in running.items() if not future.done()],
                'jobs': {identity: {**self.entry(result, folder), 'states': plan.jobs[identity].states}
                         for identity, result in results.items()},
                'states': [{stage.id: {name: record_path(output['published'], folder) for name, output in
                                       results[plan.job_of[state, stage.index]]['outputs'].items()}
                            for stage in plan.stages if plan.job_of[state, stage.index] in results}
                           for state in range(plan.states)],
                'summary': {'states': plan.states, 'jobs': len(plan.jobs),
                            'run': sum(1 for result in results.values() if not result['linkedFrom']),
                            'linked': sum(1 for result in results.values() if result['linkedFrom']),
                            'starts': sum(result['starts'] for result in results.values()),
                            'seconds': round(time.monotonic() - started, 3), 'warnings': self.warnings}}
            if fault:
                record['fault'] = fault.to_dict()
            with open(os.path.join(folder, 'run.json.part'), 'w', encoding='utf-8') as handle:
                json.dump(record, handle, indent=1)
            os.replace(handle.name, os.path.join(folder, 'run.json'))
            return record, time.monotonic(), time.monotonic() - began

        _, kept, cost = keep('running')
        changed = False
        bounded = readiness and bool({'memoryMB', 'maxOutputMB', 'maxSeconds'} & plan.document['execution'].keys())
        with futures.ThreadPoolExecutor(limits['maxWorkers']) as pool:
            while waiting or running:
                if failure is None and plan.lookup.late:
                    try:
                        plan = self.learn(plan, results, base)
                    except Fault as fault:
                        failure = fault
                    waiting = {identity: job for identity, job in plan.jobs.items() if identity not in results
                               and identity not in {job.id for job in running.values()}}
                first = plan.sequence[0]
                if self.measured is None and not failure and not plan.pending and all(
                        plan.job_of[first, stage.index] in results for stage in plan.stages):
                    self.measured = projection(plan, results)
                    if bounded and self.measured['outputMB'] is not None:
                        free = resources['available']['outputMB']
                        if free is not None and self.measured['outputMB'] > free:
                            self.measured['exceeded']['freeMB'] = {'projected': self.measured['outputMB'], 'limit': free}
                    if bounded and self.measured['exceeded'] and waiting:
                        failure = Fault('RESOURCE_LIMIT', 'The first state projects work beyond the execution budget. '
                                        'Review the projection or increase the limit.', '/execution',
                                        projection=self.measured)
                for job in list(waiting.values()):
                    if bounded and self.measured is None and first not in job.states:
                        continue
                    wanted = failure is None and not self.stopping.is_set() and job.stage.id not in plan.pending
                    if wanted and all(need in results for need in job.needs.values()) and self.room(
                            job, running, waiting, limits):
                        running[pool.submit(self.execute, plan, job, results, folder, base)] = waiting.pop(job.id)
                        changed = True
                if not running:
                    if waiting and failure is None and not self.stopping.is_set():
                        failure = Fault('INCOMPLETE_PLAN', 'No job can supply the remaining requested results.',
                                        '/stages', pending=sorted(plan.pending), jobs=list(waiting))
                    break
                delay = max(0, kept + 20 * cost - time.monotonic()) if changed else None
                finished = futures.wait(running, timeout=delay, return_when=futures.FIRST_COMPLETED).done
                if not finished:
                    _, kept, cost = keep('running')
                    finished = futures.wait(running, return_when=futures.FIRST_COMPLETED).done
                for done in finished:
                    job = running.pop(done)
                    try:
                        results[job.id] = done.result()
                        peak = results[job.id]['peakMemoryBytes']
                        if peak:
                            self.peaks[job.stage.id] = max(peak, self.peaks.get(job.stage.id, 0))
                    except Fault as fault:
                        failure = failure or fault
                changed = True
                if (waiting or running) and time.monotonic() - kept >= 20 * cost:
                    _, kept, cost = keep('running')
                    changed = False
        if not failure and not plan.pending and self.measured is None and len(results) == len(plan.jobs):
            self.measured = projection(plan, results)
        if self.stopping.is_set() and len(results) < len(plan.jobs):
            failure = Fault('RUN_STOPPED', f'the run was stopped with {len(results)} of {len(plan.jobs)} jobs finished',
                            '')
        if self.reopened:
            self.warnings.append(
                f'{self.memory[0].upper()}{self.memory[1:]} could not hold every application this run needs '
                f'at once. {len(self.reopened)} time(s) an application was closed while still needed, giving up '
                f'{sum(given for given, _ in self.reopened) / (1 << 30):.2f} GB it held, and starting it again '
                f'took {sum(seconds for _, seconds in self.reopened):.1f} s.')
        if any(self.copied):
            self.warn(f'This storage could not make a link, so {sum(self.copied):,} bytes that the run folder '
                      'already held were copied and are on disk twice.')
        moved = swapped() - swap
        if moved >= MB:
            self.warn(f'The machine moved {moved / MB:.0f} MB to or from swap during this run, for this run or for '
                      'another program; what that cost in time is not estimated yet.')
        status = 'complete' if failure is None else 'stopped' if failure.code == 'RUN_STOPPED' else 'failed'
        record = keep(status, failure)[0]
        if failure:
            raise failure
        return {**record, 'folder': folder}

    def learn(self, plan, results, base):
        """A sweep whose length arrives late (design 5.3). Once the inputs of its stage exist
        at the state that runs first, the stage's adaptor says what its values are, and the
        plan is made again with them: the jobs that have run are the same jobs in it. Gives
        the plan to go on with."""
        told = dict(plan.lookup.told)
        for index in plan.lookup.late:
            job = plan.jobs[plan.job_of[plan.sequence[0], index]]
            if all(need in results for need in job.needs.values()):
                found = job.stage.adaptor.selected(self.document(plan, job, results), base, f'/stages/{index}/document')
                told.update({(job.stage.id, place): values for place, values in found.items()})
        if len(told) == len(plan.lookup.told):
            return plan
        plan = Plan(plan.template, plan.parameters, self.adaptors, told, plan.site)
        if plan.problems:
            raise plan.problems[0]
        return plan

    def document(self, plan, job, results, path=True):
        """A job's document with every value in place. The output of an earlier job stands
        as its path, or as its content where the document is read for what goes into the job."""
        def read(identity, name):
            output = results[job.needs[identity]]['outputs'][name]
            return output['value'] if 'value' in output else output['path'] if path else 'sha256:' + output['sha256']
        return realise(job.stage.resolved, Context(plan.position(job.states[0]), read))

    def warn(self, message):
        """Tell the user now, and again in the summary of the run."""
        log.warning(message)
        self.warnings.append(message)

    def key(self, stage):
        """Which worker a stage's jobs go to: one per application and place. None for an
        adaptor that runs each job as a process of its own."""
        if not stage.adaptor.inside:
            return None
        try:
            selected = self.applications.get(stage.id) or installation(stage, None)
            return (selected['program'], tuple(selected.get('flags', stage.adaptor.flags)), stage.adaptor.inside)
        except Fault as fault:
            fault.location = f'/stages/{stage.index}/document' + fault.location
            raise

    def room(self, job, running, waiting, limits):
        """Whether this job can start beside the ones running: within the budget, and its
        application free. Release derived data before closing idle workers, preferring
        the lowest measured restart cost per byte among workers needed again."""
        key, busy = self.keys[job.stage.index], [self.keys[other.stage.index] for other in running.values()]
        used = sum(other.stage.execution.get('cpus', 1) for other in running.values())
        if len(running) >= limits['maxWorkers'] or (key and key in busy) or (
                used + job.stage.execution.get('cpus', 1) > limits['cpus']):
            return False
        if limits['memoryMB'] is None:
            return True

        def needs(one):
            worker = self.workers.get(self.keys[one.stage.index])
            return max(one.stage.execution.get('memoryMB', 0), self.peaks.get(one.stage.id, 0) / MB,
                       worker.memory / MB if worker else 0)

        used = sum(needs(other) for other in running.values()) + needs(job)
        later = [self.keys[other.stage.index] for other in waiting.values() if other is not job]
        with self.lock:
            local = sorted((other for other in self.workers if other != key and other not in busy),
                           key=lambda other: later.index(other) if other in later else len(later), reverse=True)
        available = (limits['memoryMB'] - used) * MB
        with self.session._spare(available - sum(self.workers[other].memory for other in local)) as spare:
            idle = [(spare, other) for other in spare] + [(self.workers, other) for other in local]

            def short():
                return sum(pool[other].memory for pool, other in idle) > available

            for pool, other in idle:
                if not short():
                    break
                worker = pool[other]
                began = time.monotonic()
                freed = worker.release()
                self.reclaims.append({'action': 'release', 'program': worker.name, 'freedBytes': freed,
                                      'seconds': time.monotonic() - began})
                if freed >= MB and pool is self.workers and other in later:
                    self.warn(f'{pool[other].name} let go of {freed / MB:,.0f} MB that it can make again, to '
                              f'stay within {self.memory}. It is needed again later and will make it again.')
            while idle and short():
                unused = [item for item in idle if item[0] is spare or item[1] not in later]
                pool, chosen = unused[0] if unused else min(idle, key=reopening_cost)
                idle.remove((pool, chosen))
                with self.lock:
                    worker = pool.pop(chosen)
                self.reclaims.append({'action': 'close', 'program': worker.name, 'heldBytes': worker.memory,
                                      'restartSeconds': worker.seconds})
                worker.close()
                if pool is self.workers and chosen in later:
                    self.closed[chosen] = worker.memory
                    self.warn(f'{worker.name} was closed to stay within {self.memory}. '
                              'It is needed again later and will be started again.')
        return used <= limits['memoryMB'] or not running

    def entry(self, result, folder):
        """One job as the record keeps it: paths relative to the run folder."""
        entry = {key: value for key, value in result.items() if key != 'outputs'}
        entry['folder'] = record_path(result['folder'], folder)
        entry['outputs'] = {name: {**output, **{key: record_path(output[key], folder)
                                                for key in ('path', 'published', 'metadata') if key in output}}
                            for name, output in result['outputs'].items()}
        return entry

    def execute(self, plan, job, results, folder, base):
        stage, location = job.stage, f'/stages/{job.stage.index}/document'
        document = self.document(plan, job, results)
        inputs, handed = {}, {}     # by label for the record; by path for the application
        for label, path in stage.adaptor.files(document, base).items():
            if path.startswith(folder + os.sep):
                continue    # the output of an earlier job of this run, bound when it was written
            if not os.path.exists(path):
                raise Fault('INPUT_MISSING', f'the input {path} does not exist', location, input=label)
            inputs[label] = handed[path] = self.content(path)
        for need in job.needs.values():
            handed.update({output['path']: output['sha256'] for output in results[need]['outputs'].values()})
        identity = digest([stage.adaptor.version, self.keys[stage.index],
                           self.document(plan, job, results, False), inputs])
        work = os.path.join(folder, 'jobs', f'{stage.id}-{job.id}')
        declared = stage.adaptor.outputs(document, location)
        with self.lock:
            earlier = self.finished.get(identity)
            if earlier is None:
                self.finished[identity] = threading.Event()
        if isinstance(earlier, threading.Event):
            earlier.wait()
            earlier = self.finished.get(identity)
            if not isinstance(earlier, dict):
                raise Fault('JOB_FAILED', 'an identical job failed', location, stage=stage.id)
        try:
            result = self.produce(plan, job, document, declared, earlier, work, folder, base, location, handed)
        except BaseException:
            if earlier is None:
                self.finished.pop(identity).set()
            raise
        result['inputs'] = inputs
        if earlier is None:
            placeholder, self.finished[identity] = self.finished[identity], result
            placeholder.set()
        return result

    def content(self, path):
        """Guarantee 2 for a file outside the run: its content, read once in a run and again
        only if its size or time of change has changed since."""
        with self.reading:
            now, known = stamp(path), self.bound.get(path)
            if known is None or known[0] != now:
                known = self.bound[path] = (now, file_digest(path))
            return known[1]

    def produce(self, plan, job, document, declared, earlier, work, folder, base, location, handed):
        """Run the job, or take the outputs of the identical job this run has finished; then read
        the outputs and publish each under the name that says what it is. Taking and
        publishing are by link, or by copy where no link can be made."""
        stage = job.stage
        copy = stage.execution.get('copyOutputs', False)
        shared, reused = None, {}
        if earlier is not None:
            reused = earlier['outputs']
            measured = {'seconds': 0, 'peakMemoryBytes': 0, 'linkedFrom': earlier['folder'], 'starts': 0}
        elif stage.adaptor.inside:
            key, names = stage.adaptor.shared_outputs(document) if hasattr(stage.adaptor, 'shared_outputs') else (None, [])
            if names:
                shared = digest([stage.index, key, names, handed])
                producer, reused = self.shared.get(shared, (None, {}))
            measured = self.apply(stage, document, handed, work, base, location, list(reused))
            if reused:
                measured['reusedOutputs'] = dict.fromkeys(reused, producer)
        else:
            measured = self.start(stage, document, work, folder, base, location)
        outputs = {}
        for name, output in declared.items():
            path = inside(work, output['path'], location)
            if name in reused:
                source = reused[name]['path']
                if shared and (not os.path.exists(source) or file_digest(source, self.read) != reused[name]['sha256']):
                    raise Fault('INPUT_CHANGED', f'the earlier output {name!r} changed before reuse', location,
                                stage=stage.id, output=name)
                self.copied.append(link(source, path, copy))
                if os.path.exists(source + COMPANION):
                    self.copied.append(link(source + COMPANION, path + COMPANION, copy))
            if not os.path.exists(path):
                raise Fault('OUTPUT_MISSING', f'the job did not write its output {output["path"]!r}', location,
                            stage=stage.id, output=name)
            published = os.path.join(folder, 'outputs', stage.id, named(output['path'], job.properties))
            outputs[name] = {'path': path, 'published': published,
                             'sha256': earlier['outputs'][name]['sha256'] if earlier else file_digest(path, self.read)}
            if 'value' in output:
                outputs[name]['value'] = self.value(path, output, location, name)
            self.copied.append(link(path, published, copy))
            if os.path.exists(path + COMPANION):
                outputs[name]['metadata'] = self.describe(path, published, outputs[name]['sha256'], job)
        if shared and not reused:
            self.shared[shared] = job.id, {name: outputs[name] for name in names}
        written = sum(size(output['path']) for name, output in outputs.items() if name not in reused)
        return {'stage': stage.id, 'folder': work, 'needs': job.needs, 'outputs': outputs,
                'bytesWritten': written, **measured}

    def describe(self, path, published, sha256, job):
        """Publish what the adaptor knows about an output beside it, completed with the
        file it describes, that file's properties and every set of sweep values it is the
        result for."""
        with open(path + COMPANION, encoding='utf-8') as handle:
            known = json.load(handle)
        known = {'version': METADATA, **known, 'properties': job.properties, 'sweepValues': job.values,
                 'artifact': {**known.get('artifact', {}), 'file': os.path.basename(published), 'sha256': sha256}}
        with open(published + COMPANION, 'w', encoding='utf-8') as handle:
            json.dump(known, handle, indent=1)
        return published + COMPANION

    def value(self, path, output, location, name):
        """An output that is a value: read from the file the job wrote, in its declared type."""
        with open(path, encoding='utf-8') as handle:
            content = handle.read()
        try:
            value = json.loads(content) if output['value'] == 'json' else content.strip()
            return expr.to_json(expr.coerce(value, output['type']))
        except (ValueError, expr.ExprFault) as problem:
            raise Fault('OUTPUT_TYPE', f'the output {name!r} is not {output["type"]}: {problem}', location) from None

    def apply(self, stage, document, handed, work, base, location, reused):
        """Policy 5 for a kept-open application: apply the job to the open worker, starting
        one if none is open. If a worker that has done earlier jobs fails, the job is tried
        once more in a fresh application; only a failure there is the job's failure."""
        key, starts, starting = self.keys[stage.index], 0, 0
        deadline = deadline_for(stage)
        while True:
            with self.lock:
                worker = self.workers.get(key)
            fresh = worker is None
            mark = 0
            try:
                if fresh:
                    worker = Worker([key[0], *key[1]], key[2], self.session._log(), interruptible=True,
                                    environment=self.session._worker_environment)
                earlier, mark = worker.jobs, os.path.getsize(worker.log.name)
                os.makedirs(work)
                with self.active(worker.process, stage, deadline):
                    if fresh:
                        worker.ready()
                        starts, starting = starts + 1, starting + worker.seconds
                        with self.lock:
                            self.workers[key] = worker
                            if key in self.closed:
                                self.reopened.append((self.closed.pop(key), worker.seconds))
                    measured = worker.apply(document, work, handed, base, reused)
            except (WorkerFailure, Fault) as failure:
                if worker is not None:
                    with self.lock:
                        self.workers.pop(key, None)
                    self.said(worker, mark, work)
                    worker.close()
                if isinstance(failure, Fault):
                    raise
                if worker is None or not earlier or self.stopping.is_set():
                    raise Fault('JOB_FAILED', 'the job failed in a freshly started application', location,
                                stage=stage.id, log=work + '.log', tail=str(failure)[-2000:]) from None
                log.debug('%s failed job %s after %d earlier jobs; trying once in a fresh application.\n%s',
                          worker.name, os.path.basename(work), earlier, failure)
                shutil.rmtree(work)
                continue
            self.said(worker, mark, work)
            return {'seconds': round(measured['seconds'], 3), 'peakMemoryBytes': measured['peakMemoryBytes'],
                    'memoryBytes': measured['memoryBytes'], 'linkedFrom': None, 'starts': starts,
                    'startSeconds': round(starting, 3)}

    def said(self, worker, mark, work):
        """Keep what the application printed during one job beside that job's folder."""
        worker.log.flush()
        with open(worker.log.name, 'rb') as whole, open(work + '.log', 'wb') as log_of_job:
            whole.seek(mark)
            shutil.copyfileobj(whole, log_of_job)

    def imported(self, path, folder):
        """A file or folder from outside the run, copied into the run once. Jobs are handed it
        from there, so the run is complete in itself and cannot change the user's own files."""
        kept = os.path.join(folder, 'inputs', self.content(path)[:16], os.path.basename(os.path.normpath(path)))
        with self.reading:
            if not os.path.exists(kept):
                link(path, kept, copy=True)
        return kept

    def start(self, stage, document, work, folder, base, location):
        """Run one job as a process in its own folder and measure it. The job is handed each
        input as it was left: the files its operation is declared to change are copied, the
        rest linked. A linked file that the job changed all the same belongs to an earlier
        job, which is an error."""
        selected = self.applications.get(stage.id)
        if selected and hasattr(stage.adaptor, 'checked_command'):
            spec = stage.adaptor.checked_command(document, work, base, selected)
        else:
            spec = stage.adaptor.command(document, work, base)
        os.makedirs(work)
        linked = {}
        for name, source in spec.get('links', {}).items():
            if not source.startswith(folder + os.sep) and not stage.execution.get('linkExternalInputs'):
                source = self.imported(source, folder)
            for path, size_of, changed_at in stamp(source):
                part = os.path.normpath(os.path.join(name, os.path.relpath(path, source)))
                copy = rewritten(os.path.relpath(part, name) if os.path.isdir(source) else name,
                                 spec.get('changes', {}).get(name, ()))
                self.copied.append(link(path, inside(work, part, location), copy or stage.execution.get('copyOutputs')))
                if not copy and not os.path.isdir(path):
                    linked[path] = (part, size_of, changed_at)
        log = work + '.log'
        streams = {'stdin': subprocess.DEVNULL, 'stdout': None}
        began = time.monotonic()
        with open(log, 'wb') as errors:
            try:
                if spec.get('stdin'):
                    streams['stdin'] = open(inside(work, spec['stdin'], location), 'rb')
                streams['stdout'] = open(inside(work, spec['stdout'], location), 'wb') if spec.get('stdout') else errors
                process = subprocess.Popen(spec['argv'], cwd=work, stderr=errors, start_new_session=True, **streams)
                with self.active(process, stage, deadline_for(stage)):
                    if hasattr(os, 'wait4'):
                        _, status, usage = os.wait4(process.pid, 0)
                        process.returncode = os.waitstatus_to_exitcode(status)
                        peak = usage.ru_maxrss * (1 if sys.platform == 'darwin' else 1024)
                    else:
                        process.wait()
                        peak = None
            except OSError as problem:
                raise Fault('JOB_FAILED', f'the job could not be started: {problem}', location, stage=stage.id,
                            command=spec['argv']) from None
            finally:
                for stream in streams.values():
                    if hasattr(stream, 'close') and stream is not errors:
                        stream.close()
        if process.returncode != 0:
            with open(log, 'rb') as handle:
                tail = handle.read()[-2000:].decode(errors='replace')
            raise Fault('JOB_FAILED', f'the job ended with exit code {process.returncode}', location, stage=stage.id,
                        command=spec['argv'], exitCode=process.returncode, log=log, tail=tail)
        spoilt = sorted(part for path, (part, *was) in linked.items() if stamp(path)[0][1:] != tuple(was))
        if spoilt:
            raise Fault('INPUT_CHANGED', f'the job changed {len(spoilt)} file(s) that it was handed by link and that '
                        'belong to an earlier job; declare them as changed so that the job gets its own copy',
                        location, stage=stage.id, files=spoilt[:20])
        return {'seconds': round(time.monotonic() - began, 3), 'peakMemoryBytes': peak,
                'linkedFrom': None, 'starts': 1}


def reopening_cost(item):
    """Measured seconds of restart per byte released. Ties keep furthest-use order."""
    pool, key = item
    worker = pool[key]
    return worker.seconds / max(worker.memory, 1)


def deadline_for(stage):
    """A job limit is opt-in. A retry uses the time that remains."""
    timeout = stage.execution.get('timeoutSeconds')
    return time.monotonic() + timeout if timeout else None


def installation(stage, cache):
    """Resolve the worker launch once. A missing cache explicitly skips readiness probes."""
    ranks = int(stage.execution.get('ranks', 1))
    if ranks > 1:
        return stage.adaptor.parallel(stage.resolved, ranks, cache)
    if cache is not None and hasattr(stage.adaptor, 'readiness'):
        return stage.adaptor.readiness(stage.resolved, cache)
    return stage.adaptor.locate(stage.resolved)


def ready(plan):
    """Readiness: every application the plan needs is on this machine."""
    applications, cache = {}, {}
    for stage in plan.stages:
        try:
            selection = installation(stage, cache)
            if selection is None and hasattr(stage.adaptor, 'locate_series'):
                contexts = (Context(plan.position(state)) for state in plan.sequence)
                selection = stage.adaptor.locate_series(stage.resolved, contexts)
            if selection is not None:
                selection = {'licence': 'unknown', **selection}
                if selection['licence'] == 'unavailable':
                    raise Fault('LICENCE_UNAVAILABLE', 'The adaptor reports no licence for this stage. '
                                'Check the site licence before running.', application=selection)
            applications[stage.id] = selection
        except Fault as fault:
            fault.location = f'/stages/{stage.index}/document' + fault.location
            raise
    return applications


def compare(first, second, pairs=None, adaptors=None):
    """Guarantee 1 as a check: every output that differs between two runs of one template,
    state by state. Each output is compared by the adaptor that wrote it, which is how an
    application's declared variation (a time of writing, say) is allowed for. `first` and
    `second` are records as `run` returns them; `pairs` names a state in each and defaults
    to comparing the same state numbers, including missing states on either side."""
    available = adaptors or registry.installed()
    differences = []
    if pairs is None:
        count = max(record['summary']['states'] for record in (first, second))
        pairs = [(index, index) for index in range(count)]
    for one, other in pairs:
        for stage in first['template']['stages']:
            adaptor = available[stage['document']['version']]
            left = publications(first, one, stage['id'])
            right = publications(second, other, stage['id'])
            if left is None or right is None:
                differences.append({'stage': stage['id'], 'output': None, 'states': [one, other]})
                continue
            for name in sorted(left.keys() | right.keys()):
                if not left.get(name) or not right.get(name) or not adaptor.same(name, left[name], right[name]):
                    differences.append({'stage': stage['id'], 'output': name, 'states': [one, other]})
    return differences


def publications(record, state, stage):
    """Verify that a state points to that job's own published files before comparing them."""
    if not 0 <= state < len(record['states']) or stage not in record['states'][state]:
        return None
    jobs = [job for job in record['jobs'].values() if job['stage'] == stage and state in job['states']]
    if len(jobs) != 1:
        return None
    named = record['states'][state][stage]
    outputs = jobs[0]['outputs']
    paths = {}
    for name in named.keys() | outputs.keys():
        paths[name] = None
        if name in outputs and named.get(name) == outputs[name]['published']:
            path = os.path.join(record['folder'], named[name])
            if os.path.exists(path):
                paths[name] = path
    return paths
