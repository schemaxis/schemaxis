# Copyright (C) 2026 David L. F. Gaden
"""Submit a complete ParaView publication schedule to the workspace's core session."""
import hashlib
import json
from pathlib import Path

from schemaxis_core import Adaptor, Fault
from schemaxis_core.adaptors import file_digest
from schemaxis_adaptors.native import select
from schemaxis_adaptors.paraview import ParaView

from schemaxis.artifact_names import run_root
from schemaxis.artifacts import atomic_json
from schemaxis.core.faults import Fault as NativeFault
from schemaxis.core.runners import Interpreter
from schemaxis.errors import SchemaxisError, fail
from .mvp.runners import publication_interpreter, PARAVIEW_OFFSCREEN


def interpreter_for(roots):
    """Probe the configured pvbatch with the native API before inspection or execution."""
    program = publication_interpreter(roots).executable
    try:
        selected = select(ParaView(), [str(program)], {})
    except Fault as error:
        fail(error.code, error.message, '$.interpreter', **error.observed)
    return Interpreter('paraview', selected['program'], selected['version'])


class Publication(Adaptor):
    """One already planned input, with its original expressions opaque to the outer grammar."""
    version = 'schemaxis.paraview.publication/1'
    inside = str(Path(__file__).with_name('studio_worker.py'))
    flags = PARAVIEW_OFFSCREEN

    def __init__(self, interpreter):
        self.interpreter = interpreter

    def locate(self, document):
        """Use the same executable for source inspection, batch work and the recorded version."""
        return {'program': self.interpreter.executable, 'version': self.interpreter.version}

    def check(self, document, location):
        """Preserve the adaptor's own validation of the materialised pipeline."""
        from .job import plan
        plan(json.loads(document['source']))

    def outputs(self, document, location):
        """Publish the native files and all of their companions as one tree."""
        return {'result': {'path': 'native', 'type': 'paraview-checkpoint'}}

    def files(self, document, base):
        """Fingerprint selected reader files and the case siblings read by OpenFOAM."""
        paths = {}
        from .job import plan
        master, scenes, _ = plan(json.loads(document['source']))
        active = {key for scene in scenes for key in scene['selection']['order']}
        for key in sorted(active):
            node = master.nodes[key]
            options = node['options']
            if node['filter'] == 'foam' and isinstance(options.get('file'), str):
                marker = Path(base)/options['file']
                if not marker.is_file():
                    raise Fault('INPUT_MISSING', 'The OpenFOAM case marker is missing', key)
                paths[key] = str(marker.resolve().parent)
            elif not node['inputs'] and isinstance(options.get('files'), list):
                for index, name in enumerate(options['files']):
                    if isinstance(name, str):
                        paths[f'{key}/{index}'] = str((Path(base)/name).resolve())
        return paths


def retain_failure(directory):
    """Keep the original adaptor diagnostic when the core reports a failed job."""
    jobs = directory/'scheduler/jobs'
    try:
        path, = jobs.glob('studio-*/native/verification.json')
        if path.is_symlink() or not path.resolve().is_relative_to(jobs.resolve()):
            return
        receipt = json.loads(path.read_bytes())
        if receipt['status'] == 'failed' and receipt.get('fault'):
            NativeFault(**receipt['fault'])
            atomic_json(directory/'verification.json', receipt)
    except (KeyError, OSError, TypeError, ValueError):
        return


def submit(owner, interpreter, snapshot, digest, master, directory, timeout):
    """Keep the core's native tree intact and expose its receipt to the original verifier."""
    adaptor = Publication(interpreter)
    document = {'version': adaptor.version, 'source': json.dumps(master.document),
                'outputRoot': str(run_root(directory)), 'runtimeVersion': interpreter.version}
    folder = directory/'scheduler'
    try:
        result = owner.submit(adaptor, interpreter, snapshot, digest, document, folder, timeout)
    except SchemaxisError as error:
        if error.fault.code == 'JOB_FAILED':
            retain_failure(directory)
        raise
    if result['status'] != 'complete' or len(result['jobs']) != 1:
        fail('INCOMPLETE_EXECUTION', 'Expected one completed publication job', str(folder))
    identity, job = next(iter(result['jobs'].items()))
    path = folder/job['outputs']['result']['path']
    receipt = json.loads((path/'verification.json').read_text())
    atomic_json(directory/'verification.json', receipt)
    worker = json.loads((path.parent/'worker.json').read_text())
    return {'interpreter': interpreter.to_dict(), 'schedulerRecord': 'scheduler/run.json',
            'schedulerSha256': file_digest(folder/'run.json'), 'job': identity, 'worker': worker}


def verify(directory, submission, document, receipt):
    """Recheck the job, its input, native output and published copy on every reopen."""
    root = directory/'scheduler'
    if root.is_symlink() or (root/'run.json').is_symlink():
        fail('VERIFICATION_FAILED', 'Unexpected link in the scheduler record', str(root))
    data = (root/'run.json').read_bytes()
    if hashlib.sha256(data).hexdigest() != submission['schedulerSha256']:
        fail('VERIFICATION_FAILED', 'Scheduler record changed after submission', str(root))
    record = json.loads(data)
    stage, = record['template']['stages']
    application = record['applications']['studio']
    job = record['jobs'][submission['job']]
    output = job['outputs']['result']
    if (submission['schedulerRecord'] != 'scheduler/run.json' or record['status'] != 'complete'
            or len(record['jobs']) != 1 or stage['id'] != 'studio' or job['stage'] != 'studio' or
            job['folder'] != 'jobs/studio-' + submission['job'] or
            output['path'] != job['folder'] + '/native' or output['published'] != 'outputs/studio/native' or
            stage['document']['version'] != Publication.version or
            json.loads(stage['document']['source']) != document or
            application['program'] != submission['interpreter']['executable'] or
            application['version'] != submission['interpreter']['version']):
        fail('VERIFICATION_FAILED', 'Scheduler execution differs from the submitted pipeline', str(root))
    worker = (root/job['folder']/'worker.json').resolve()
    if not worker.is_relative_to(root.resolve()) or json.loads(worker.read_text()) != submission['worker']:
        fail('VERIFICATION_FAILED', 'Scheduled worker evidence changed', str(root))
    for name in ('path', 'published'):
        path = (root/output[name]).resolve()
        if (not path.is_relative_to(root.resolve()) or not path.is_dir() or
                file_digest(path) != output['sha256'] or
                json.loads((path/'verification.json').read_text()) != receipt):
            fail('VERIFICATION_FAILED', 'Scheduled ParaView output changed', str(path))
