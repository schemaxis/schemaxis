# Copyright (C) 2026 David L. F. Gaden.
"""Layer 4, Studio: runs, loosely joined (decision 28).

A run is the core's command line in a process of its own, in a session of its own,
writing into a new folder beside the saved file: `runs/<file name>-<time>`. The
command line has Studio's interpreter, environment and working folder, as if typed
where Studio was started, so its stages see what they would see under it. It goes
on when Studio closes. What Studio shows of a run is read from that folder's
`run.json`; Studio keeps no record of runs. It holds only the processes it started,
so that Stop can ask one of them to end, which the command line does by stopping
its run."""
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time

from .workflow import lone, unfilled, workflow, placed

FIRST_ANSWER = 15       # seconds a Run request waits for the run's record or the command line's answer


def runs_folder(path):
    return Path(path).parent / 'runs'


def stem(path):
    return Path(path).name.rsplit('.', 1)[0]


def named_for(path, name):
    """Whether a run folder has the name Studio gives a run of this file,
    `<file name>-<time>` with a count if needed, and not that of a longer name."""
    return re.fullmatch(re.escape(stem(path)) + r'-\d{8}T\d{6}Z(-\d+)?', name) is not None


def active_job_count(record):
    """Count in-flight plan jobs when a running record reports them."""
    if record.get('version') != 'schemaxis.run/1' or record.get('status') != 'running':
        return None
    active, plan, finished = record.get('activeJobs'), record.get('plan'), record.get('jobs')
    if not isinstance(active, list) or not isinstance(plan, dict) or not isinstance(finished, dict):
        return None
    jobs = plan.get('jobs')
    if not isinstance(jobs, list) or not all(isinstance(job, dict) and
                                            isinstance(job.get('id'), str) for job in jobs):
        return None
    planned = {job['id'] for job in jobs}
    if (all(isinstance(identity, str) and identity and identity in planned and identity not in finished
            for identity in active) and len(set(active)) == len(active)):
        return len(active)
    return None


def record_of(folder):
    """Project the record's status, write time, fault and optional job count."""
    try:
        with open(folder / 'run.json', encoding='utf-8') as handle:
            record = json.load(handle)
        if not isinstance(record, dict):
            raise ValueError('Expected a JSON object.')
        row = {key: record.get(key) for key in ('status', 'written', 'fault')}
        count = active_job_count(record)
        if count is not None:
            row['activeJobCount'] = count
        return row
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {'status': 'unreadable', 'written': None, 'fault': None}


class Process:
    """A run Studio started: the command line's process and what it printed."""

    def __init__(self, document, folder, process, output, errors, wrapper):
        self.document, self.folder, self.process = document, folder, process
        self.output, self.errors, self.wrapper = output, errors, wrapper
        self.answer = None      # what the command line printed, once it has ended
        self.message = ''       # the end of what it wrote to its error stream

    def alive(self):
        return self.process.poll() is None

    def wait(self):
        self.process.wait()
        self.output.seek(0)
        self.errors.seek(0)
        text = self.output.read().decode(errors='replace')
        self.message = self.errors.read().decode(errors='replace')[-4000:]
        self.output.close()
        self.errors.close()
        self.forget_wrapper()
        try:
            self.answer = json.loads(text)
        except ValueError:
            self.answer = text

    def forget_wrapper(self):
        if self.wrapper:
            try:
                os.unlink(self.wrapper)
            except FileNotFoundError:
                pass
            self.wrapper = None


class Runs:
    """The processes this Studio started, by run folder."""

    def __init__(self):
        self.lock = threading.Lock()
        self.started = {}

    def start(self, path, parameters=None):
        """Run the saved file, with a saved parameters file if one is given. Gives the new
        run folder once its record exists, or the problems the command line answered with."""
        path = Path(path)
        with open(path, encoding='utf-8') as handle:
            document = json.load(handle)
        refused = unfilled(document)
        if refused:
            return {'problems': refused, 'refused': True}
        template, wrapper = path, None
        if lone(document):
            wrapper = template = path.with_name(f'.{path.name}.{os.getpid()}.{time.monotonic_ns()}.stage.json')
            with open(wrapper, 'w', encoding='utf-8') as handle:
                json.dump(workflow(document), handle, indent=1)
        with self.lock:
            moment = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
            folder = runs_folder(path) / f'{stem(path)}-{moment}'
            count = 1
            while folder.exists() or str(folder) in self.started:
                count += 1
                folder = runs_folder(path) / f'{stem(path)}-{moment}-{count}'
            argv = [sys.executable, '-m', 'schemaxis_core', 'run', str(template)]
            if parameters:
                argv.append(str(parameters))
            output, errors = tempfile.TemporaryFile(), tempfile.TemporaryFile()
            process = subprocess.Popen(argv + ['--folder', str(folder)], stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=errors, start_new_session=True)
            run = self.started[str(folder)] = Process(str(path), str(folder), process, output, errors, wrapper)
        watcher = threading.Thread(target=run.wait, daemon=True)
        watcher.start()
        deadline = time.monotonic() + FIRST_ANSWER
        while time.monotonic() < deadline and run.alive() and not (folder / 'run.json').exists():
            time.sleep(0.05)
        if not run.alive():
            watcher.join(FIRST_ANSWER)
        if run.answer is not None and not (folder / 'run.json').exists():
            with self.lock:
                self.started.pop(str(folder))
            answer = run.answer if isinstance(run.answer, list) else [
                {'code': 'RUN_NOT_STARTED', 'message': (run.message or str(run.answer)).strip(), 'location': '',
                 'observed': {}}]
            return {'problems': placed(answer, document)}
        if (folder / 'run.json').exists():
            run.forget_wrapper()
        return {'folder': str(folder), 'name': folder.name}

    def listing(self, paths):
        """For each open file, its runs as their records say, oldest first."""
        result = {}
        with self.lock:
            started = dict(self.started)
        for path in paths:
            rows = []
            folder = runs_folder(path)
            names = sorted(child.name for child in folder.iterdir() if child.is_dir()
                           and named_for(path, child.name)) if folder.is_dir() else []
            for name in names:
                own = started.get(str(folder / name))
                if own and own.document != str(path):
                    continue
                record = record_of(folder / name)
                if record is None:
                    continue
                rows.append({'folder': str(folder / name), 'name': name, **record,
                             'stoppable': bool(own and own.alive())})
            going = any(row['status'] == 'running' for row in rows) or any(
                own.document == str(path) and own.alive() for own in started.values())
            result[str(path)] = {'runs': rows, 'going': going}
        return result

    def stop(self, folder):
        """Ask the command line running this folder to end: it stops its run, which
        records that it was stopped."""
        with self.lock:
            own = self.started.get(str(folder))
        if own is None or not own.alive():
            raise ValueError('Studio can stop only a run it started and that is still going')
        os.kill(own.process.pid, signal.SIGTERM)
        return {'folder': str(folder), 'requested': True}

    def close(self):
        """Studio closes; its runs go on. Wrappers already read are removed."""
        with self.lock:
            for own in self.started.values():
                if own.wrapper and Path(own.folder, 'run.json').exists():
                    own.forget_wrapper()
