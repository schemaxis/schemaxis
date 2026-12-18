# Copyright (C) 2026 David L. F. Gaden
"""Schedule a Case Runner graph on the core, retaining native operation checkpoints."""
from collections import Counter
from contextvars import copy_context
import json
from pathlib import Path

from schemaxis_core import Adaptor, Fault, Session
from schemaxis_core.lookup import IDENTIFIER
from schemaxis_core.session import _Run

from . import parallel
from .artifacts import atomic_json, file_digest
from .captured_inputs import references
from .dispatch import allocation
from .errors import fail
from .run_paths import owned_path
from .storage import digest


def eligible(jobs):
    """Leave MPI, GPU reservations, time chunks and unsupported names on their own routes."""
    return len(jobs) > 1 and all(
        IDENTIFIER.fullmatch(job['operation']) and job['timeIndices'] is None
        and job['resources']['ranks'] == 1 and not job['resources']['gpus'] for job in jobs)


class Operation(Adaptor):
    """A stage hands its verified original job record to each dependent operation."""
    version = 'schemaxis.studio.operation/1'

    def outputs(self, document, location):
        return {'receipt': {'path': 'receipt.json', 'type': 'studio-receipt'}}

    def accepts(self, document, location):
        return [(location + '/parents/' + key, value, 'studio-receipt')
                for key, value in document['parents'].items()]


def template(jobs, budget, outcomes=None):
    """Only identical roots with a known empty external input set may share an attempt."""
    counts = Counter(digest(job['document']) for job in jobs)
    stages = []
    for job in jobs:
        resources = job['resources']
        source = job['document']
        document = {'version': Operation.version, 'source': json.dumps(source, sort_keys=True),
                    'parents': {name: {'$artifact': name, 'name': 'receipt'} for name in job['dependencies']},
                    'allocation': resources}
        share = not job['dependencies'] and counts[digest(source)] > 1 and not any(references(source))
        if share:
            inputs = parallel.reusable_inputs(source) if outcomes is None else outcomes[job['id']]['inputHashes']
            share = inputs == {}
        if not share:
            document['operation'] = job['operation']
        stages.append({'id': job['operation'], 'document': document,
                       'execution': {key: resources[key] for key in ('cpus', 'memoryMB')}})
    return {'version': 'schemaxis.workflow/2', 'stages': stages,
            'execution': {key: budget[key] for key in ('maxWorkers', 'cpus', 'memoryMB')}}


class StudioRun(_Run):
    """Use core 0.1.3's process-launch boundary to run Studio's own verified worker."""

    def __init__(self, session, jobs, directory, budget, timeout, cancel, worker, progress):
        super().__init__(session)
        self.jobs = {job['operation']: job for job in jobs}
        self.directory, self.budget, self.timeout = directory, budget, timeout
        self.cancel, self.worker, self.progress = cancel, worker, progress
        self.context = copy_context()
        self.error = None
        self.receipts = {}

    def start(self, stage, document, work, folder, base, location):
        """The core has admitted this operation and resolved its producer receipts."""
        job = self.jobs[stage.id]
        self.progress(job, None)
        try:
            outcome = self.context.copy().run(self.dispatch, job, document['parents'])
            Path(work).mkdir()
            atomic_json(Path(work)/'receipt.json', outcome)
            with self.lock:
                self.receipts[stage.id] = digest(outcome)
        except Exception as error:
            with self.lock:
                if self.error is None:
                    self.error = error
            if self.cancel.is_set():
                self.stop()
            self.cancel.set()
            self.progress(job, {**job, 'status': 'failed', 'fault': str(error)})
            raise Fault('JOB_FAILED', str(error), location, stage=stage.id) from error
        self.progress(job, outcome)
        return {'seconds': outcome['seconds'], 'peakMemoryBytes': None, 'linkedFrom': None,
                'starts': 1, 'startKind': 'studio-operation'}

    def dispatch(self, job, parents):
        """Restore the original allocation, verification and cancellation scopes."""
        with allocation(job['resources'], self.cancel):
            if self.cancel.is_set():
                fail('RUNNER_CANCELLED', 'workflow cancelled before dispatch')
            completed = {}
            for name, path in parents.items():
                source = json.loads(Path(path).read_bytes())
                owner = source['operation']
                expected = self.jobs[name]
                if (self.receipts.get(owner) != digest(source) or (owner != name and (
                        source['document'] != expected['document'] or source['inputHashes'] != {}
                        or source['resources'] != expected['resources'] or expected['dependencies']))):
                    fail('VERIFICATION_FAILED', 'producer receipt differs from its job', name)
                completed[name] = [source]
            effective, handoffs = parallel.prepare_job(job, completed, self.budget, self.timeout)
            target = self.directory/job['operation']/'batch-0'/'attempt-0001'
            target.parent.mkdir(parents=True, exist_ok=True)
            return self.worker(job, effective, handoffs, target)


def execute(directory, jobs, budget, timeout, cancel, worker, progress):
    """Run one core dependency graph and project any shared operations onto their producer."""
    with Session(adaptors={Operation.version: Operation()}) as session:
        run = StudioRun(session, jobs, directory, budget, timeout, cancel, worker, progress)
        folder = directory/'.scheduler'
        try:
            result = run.run(template(jobs, budget), folder=folder, readiness=False)
        except Fault as error:
            if run.error is not None:
                raise run.error
            fail(error.code, error.message, error.location or '$', detail=error.observed)
    by_stage = {item['stage']: item for item in result['jobs'].values()}
    for job in jobs:
        item = by_stage[job['operation']]
        if item['linkedFrom']:
            path = owned_path(folder, item['outputs']['receipt']['path'])
            source = json.loads(path.read_bytes())
            if run.receipts.get(source['operation']) != digest(source):
                fail('VERIFICATION_FAILED', 'shared receipt changed', job['id'])
            progress(job, {**source, **job, 'reused': True, 'sharedWith': source['operation']})
    return file_digest(folder/'run.json')


def verify(directory, jobs, budget, saved):
    """Rebind the aggregate core record to the original authored jobs and native receipts."""
    folder = directory/'.scheduler'
    record = owned_path(directory, '.scheduler/run.json')
    if file_digest(record) != saved.get('schedulerSha256'):
        fail('VERIFICATION_FAILED', 'workflow scheduler record changed', str(record))
    data = json.loads(record.read_bytes())
    outcomes = {item['id']: item for item in saved['jobs']}
    by_stage = {item['stage']: item for item in data['jobs'].values()}
    if (data['status'] != 'complete' or data['template'] != template(jobs, budget, outcomes)
            or len(data['jobs']) != len(jobs) or set(by_stage) != {job['operation'] for job in jobs}):
        fail('VERIFICATION_FAILED', 'workflow scheduler graph differs', str(record))
    ids = {item['stage']: key for key, item in data['jobs'].items()}
    owners = {}
    for job in jobs:
        item = by_stage[job['operation']]
        output = item['outputs']['receipt']
        outcome = outcomes[job['id']]
        owner = outcome.get('sharedWith', job['operation'])
        if not isinstance(owner, str) or owner not in by_stage:
            fail('VERIFICATION_FAILED', 'unknown shared operation', job['id'])
        expected = outcomes[owner+'/0']
        if (item['needs'] != {name: ids[name] for name in job['dependencies']}
                or bool(item['linkedFrom']) != (owner != job['operation'])
                or expected['reused'] or (owner != job['operation'] and (
                    expected['document'] != job['document'] or expected['resources'] != job['resources']
                    or expected['inputHashes'] != {} or job['dependencies']
                    or outcome != {**expected, **job, 'reused': True, 'sharedWith': owner}))):
            fail('VERIFICATION_FAILED', 'workflow scheduler handoff differs', job['id'])
        for key in ('path', 'published'):
            path = owned_path(folder, output[key])
            if file_digest(path) != output['sha256'] or json.loads(path.read_bytes()) != expected:
                fail('VERIFICATION_FAILED', 'workflow scheduler receipt changed', str(path))
        owners[job['operation']] = owner
    return owners
