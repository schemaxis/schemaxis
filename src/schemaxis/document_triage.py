# Copyright (C) 2026 David L. F. Gaden.
"""Classify declared Schemaxis files without planning, binding or native execution."""
from pathlib import Path
import os
import stat

from . import authoring
from .adaptors import registry
from .core.documents import document_format
from .core.faults import SchemaxisError
from .errors import fail
from .workflow_templates import TEMPLATE_VERSION, VALUES_VERSION


EXTENSIONS = {'.json', '.yaml', '.yml', '.schemaxis'}
MANIFESTS = ('template.json', 'template.yaml', 'template.yml')
SCAN_LIMIT = 2048
DEPTH_LIMIT = 16
SKIP_DIRECTORIES = {'.git', '.hg', '.svn', '__pycache__', '.pytest_cache', '.venv', 'node_modules'}


def provider_for(version, preferred=None):
    if not isinstance(version, str):
        return None
    if version in ('schemaxis.workflow-design/1', 'schemaxis.workflow-design/2'):
        return 'workflow-design'
    if version == 'schemaxis.workflow/1':
        return 'workflow'
    if preferred and version in registry.ADAPTORS.get(preferred, {}).get('routes', {}):
        return preferred
    found = registry.routes().get(version)
    return found[0] if found else None


def local_path(path):
    if not isinstance(path, (str, Path)) or not str(path).strip() or '\x00' in str(path):
        fail('INVALID_REQUEST', 'Provide the path of a saved Schemaxis input', 'file')
    return Path(path).expanduser().absolute()


def _file(path, preferred):
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            fail('INVALID_SOURCE', 'Choose a regular input file', str(path))
        with path.open('rb') as stream:
            payload = stream.read(authoring.LIMIT + 1)
    except OSError as error:
        fail('RESOURCE_NOT_FOUND', str(error), str(path))
    if len(payload) > authoring.LIMIT:
        fail('INVALID_SOURCE', 'Source exceeds one MiB', str(path))
    try:
        source = payload.decode('utf-8')
    except UnicodeDecodeError:
        fail('INVALID_SOURCE', 'Source must be UTF-8', str(path))
    format = document_format(path)
    try:
        document, diagnostics = authoring.analyse(source, authoring.accept, format)
    except RecursionError:
        fail('INVALID_SOURCE', 'Source nesting exceeds the parser limit', str(path))
    if diagnostics:
        first = diagnostics[0]
        code = 'YAML_UNAVAILABLE' if first['code'] == 'YAML_UNAVAILABLE' else 'INVALID_SOURCE'
        fail(code, first['message'], str(path), syntax=first['code'])
    version = document.get('version')
    provider = provider_for(version, preferred)
    details = {}
    if version == TEMPLATE_VERSION:
        kind, view = 'workflow-template', 'file-inspection'
        details = {key: document[key] for key in ('id', 'title', 'revision', 'workflow')
                   if type(document.get(key)) in (str, int)}
        details['keys'] = sorted(document['parameters']) if isinstance(document.get('parameters'), dict) else []
    elif version == VALUES_VERSION:
        kind, view = 'case-parameters', 'file-inspection'
        if isinstance(document.get('template'), dict):
            details = {key: document['template'][key] for key in ('id', 'revision', 'digest')
                       if type(document['template'].get(key)) in (str, int)}
        details['keys'] = sorted(document['values']) if isinstance(document.get('values'), dict) else []
    elif provider:
        kind, view = {'workflow-design': ('workflow-design', 'designer'),
                      'workflow': ('workflow-input', 'schema-editor')}.get(provider, ('adaptor-input', 'workbench'))
    else:
        fail('UNKNOWN_VERSION', 'This file has no recognised Schemaxis document version', str(path),
             version=version if isinstance(version, str) else None)
    return {'file': str(path), 'kind': kind, 'view': view, 'version': version, 'format': format,
            'name': path.stem, 'provider': provider, **details}, source


def _manifests(directory):
    return [directory / name for name in MANIFESTS
            if not (directory / name).is_symlink() and (directory / name).is_file()]


def classify(path, preferred=None):
    """Read one explicit file, or the named manifest in an explicit template folder."""
    path = local_path(path)
    if path.is_dir():
        if path.is_symlink():
            fail('INVALID_TEMPLATE_PATH', 'Choose a template folder directly', str(path))
        manifests = _manifests(path)
        if len(manifests) != 1:
            fail('INVALID_TEMPLATE_PATH', 'Choose a folder with one template manifest, or select its manifest file',
                 str(path))
        record, source = _file(manifests[0], preferred)
        if record['kind'] != 'workflow-template':
            fail('INVALID_TEMPLATE_PATH', 'This folder does not contain a workflow template manifest', str(path))
        return {**record, 'folder': str(path)}, source
    return _file(path, preferred)


def triage(paths):
    """Bound the scan across all supplied folders. Do not follow directory symlinks."""
    records, faults, seen = [], [], set()
    remaining = SCAN_LIMIT

    def report(path, error):
        faults.append({'path': str(path), **error.fault.to_dict()})

    def inspect(path, explicit, folder=None):
        if path in seen:
            return
        try:
            record, _ = _file(path, None)
            if folder and record['kind'] == 'workflow-template':
                record['folder'] = str(folder)
            records.append(record)
            seen.add(path)
        except SchemaxisError as error:
            if explicit or path.name in MANIFESTS:
                report(path, error)
                seen.add(path)

    def scan(directory, depth=0):
        nonlocal remaining
        if depth > DEPTH_LIMIT:
            fail('SCAN_LIMIT', f'Folder depth exceeds {DEPTH_LIMIT}; choose a narrower folder', str(directory))
        entries = []
        with os.scandir(directory) as children:
            for child in children:
                remaining -= 1
                if remaining < 0:
                    fail('SCAN_LIMIT', f'Scan exceeds {SCAN_LIMIT} entries; choose a narrower folder', str(directory))
                if not child.is_symlink():
                    entries.append(Path(child.path))
        directories = []
        for path in sorted(entries):
            if path.is_dir():
                if path.name not in SKIP_DIRECTORIES:
                    directories.append(path)
            elif path.suffix.lower() in EXTENSIONS and path.is_file():
                inspect(path, False, directory if path.name in MANIFESTS else None)
        for path in directories:
            scan(path, depth + 1)

    for value in paths:
        path = local_path(value)
        try:
            if path.is_dir():
                if path.is_symlink():
                    fail('INVALID_TEMPLATE_PATH', 'Directory symlinks are not traversed', str(path))
                scan(path)
            else:
                inspect(path, True)
        except SchemaxisError as error:
            report(path, error)
        except OSError as error:
            faults.append({'path': str(path), 'code': 'DIRECTORY_UNAVAILABLE', 'message': str(error)})
    return {'files': records, 'faults': faults}
