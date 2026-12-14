# Copyright (C) 2026 David L. F. Gaden.
"""Layer 4, access: the viewer reading the record of a run (design 5.7), a run folder
written by the Schemaxis core, from its `run.json` (`schemaxis.run/1`).

What a run published is what its record says its jobs published under `outputs/`: one
entry for each publication, a folder being one entry, with the sweep values it is the
result for. Only `run.json` and the publications it names are looked at: the working
folders under `jobs/`, the copied inputs under `inputs/` and anything else are never
listed. A run.json that cannot be read, or is not such a record, leaves the folder an
ordinary one, listed whole. A record without a usable map of jobs shows no publication,
and the run's state says why. `explorer/runs.mjs` applies the same rules to a folder dropped into the
browser; both are tested on one set of cases.
"""
import json
import os
from pathlib import Path
import stat

RECORD = 'schemaxis.run/1'
STATUSES = ('running', 'complete', 'failed', 'stopped')
COMPANION = '.metadata.json'
LIMIT = 256 * 1024 * 1024
NO_JOBS = 'the record lists no jobs, so no publication can be shown'
PREFIX = 4096
SIGNS = {'part': 'run.json.part lies in the folder: the core stopped while writing its record',
         'named': 'its run.json names a Schemaxis run record that this viewer cannot read',
         'layout': 'jobs/ and outputs/ lie beside run.json, as in a run folder'}


def plain(value):
    return isinstance(value, dict)


def parse_record(text):
    """The record as (record, None), or None where the text is not a run's record."""
    try:
        value = json.loads(text)
    except ValueError:
        return None
    if not plain(value) or value.get('version') != RECORD:
        return None
    return value, None


def read_record(folder):
    """The record of the run in `folder` as (record, problem), or None where the folder
    is not a run. A run.json that is a link, not a regular file or larger than LIMIT is
    not read: the folder is then an ordinary one."""
    path = Path(folder)/'run.json'
    try:
        status = os.lstat(path)
        if not stat.S_ISREG(status.st_mode) or status.st_size > LIMIT:
            return None
        text = path.read_bytes().decode('utf-8', errors='replace')
    except OSError:
        return None
    return parse_record(text)


def head(path):
    """The first bytes of a regular file as text, or '' where it cannot be read."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return ''
        with open(path, 'rb') as handle:
            return handle.read(PREFIX).decode('utf-8', errors='replace')
    except OSError:
        return ''


def suspicion(folder):
    """For a folder whose run.json cannot be read as a run record: the signs that it is a
    run of the core that went wrong (keys of SIGNS), [] where there are none. The folder is
    listed whole either way; the signs only say why a reader should take care."""
    folder = Path(folder)
    record, part = folder/'run.json', folder/'run.json.part'
    if not (os.path.lexists(record) or os.path.lexists(part)) or read_record(folder) is not None:
        return []
    signs = ['part'] if os.path.lexists(part) else []
    if 'schemaxis.run/' in head(record) + head(part):
        signs.append('named')
    if os.path.lexists(record) and (folder/'jobs').is_dir() and (folder/'outputs').is_dir():
        signs.append('layout')
    return signs


def published_path(value):
    """A path the core publishes to, relative to the run folder: under outputs/, never out of it."""
    if not isinstance(value, str) or '\\' in value:
        return None
    parts = value.split('/')
    if len(parts) < 3 or parts[0] != 'outputs' or any(part in ('', '.', '..') for part in parts):
        return None
    return value


def sweep_sets(value):
    """Every set of sweep values, as given, that an output is the result for; None if absent."""
    return value if isinstance(value, list) and value and all(plain(entry) for entry in value) else None


def run_state(record, problem):
    """What a reader is told about the run: its status, when its record was last written,
    how far it has got, which sweep lengths have not arrived, and what could not be read."""
    plan = record.get('plan') if plain(record.get('plan')) else {}
    jobs = plan.get('jobs') if isinstance(plan.get('jobs'), list) else []
    sweeps = plan.get('sweeps') if isinstance(plan.get('sweeps'), list) else []
    fault = record.get('fault') if plain(record.get('fault')) else {}
    status, written = record.get('status'), record.get('written')
    return {'status': status if status in STATUSES else None,
            'written': written if isinstance(written, str) else None,
            'finished': len(record['jobs']) if plain(record.get('jobs')) else None,
            'planned': len(jobs) or None,
            'pending': sum(1 for sweep in sweeps if plain(sweep) and 'length' in sweep and sweep['length'] is None),
            'fault': fault.get('message') if isinstance(fault.get('message'), str) else None,
            'problem': problem}


def record_publications(record, problem):
    """The run's state and what its record says its jobs published, sorted by path, before
    anything is looked for on disk. Without a usable map of jobs there is nothing to show,
    and the state says why."""
    problems = [problem] if problem else []
    if not plain(record.get('jobs')):
        return run_state(record, '; '.join(problems or [NO_JOBS])), []
    plan = record.get('plan')
    planned = {}
    for job in plan.get('jobs', []) if plain(plan) and isinstance(plan.get('jobs'), list) else []:
        if plain(job) and isinstance(job.get('id'), str):
            planned[job['id']] = job
    found, skipped = {}, 0
    for identity, job in record['jobs'].items():
        outputs = job.get('outputs') if plain(job) else None
        if not plain(outputs):
            skipped += 1
            continue
        known = planned.get(identity, {})
        for name, output in outputs.items():
            path = published_path(output.get('published')) if plain(output) else None
            if path is None:
                skipped += 1
                continue
            stage = job.get('stage', known.get('stage'))
            found.setdefault(path, {
                'publication': path, 'output': name, 'stage': stage if isinstance(stage, str) else None,
                'properties': known.get('properties') if plain(known.get('properties')) else None,
                'sweepValues': sweep_sets(known.get('sweepValues')),
                'metadata': output['metadata'] if output.get('metadata') == path + COMPANION else None})
    if not planned:
        problems.append('the record has no plan, so sweep values come from metadata files')
    if skipped:
        problems.append(f'{skipped} job output(s) in the record could not be read')
    return run_state(record, '; '.join(problems) or None), [found[path] for path in sorted(found)]


def present(candidates, kind, state=None):
    """Keep available publications and companions. Report lost publications in the run state."""
    result = []
    missing = []
    for candidate in candidates:
        found = kind(candidate['publication'])
        if found not in ('file', 'folder'):
            missing.append(candidate['publication'])
            continue
        metadata = candidate['metadata']
        result.append({**candidate, 'folder': found == 'folder',
                       'metadata': metadata if metadata and kind(metadata) == 'file' else None})
    if missing and state is not None:
        message = f'Missing publication {missing[0]}'
        if len(missing) > 1:
            message += f' and {len(missing) - 1} more'
        state['problem'] = ' · '.join(filter(None, (state['problem'], message)))
    return result


def path_kind(folder):
    """What is at a path in a folder: 'file', 'folder' or None; links count as what they reach."""
    def kind(relative):
        path = Path(folder)/relative
        return 'file' if path.is_file() else 'folder' if path.is_dir() else None
    return kind
