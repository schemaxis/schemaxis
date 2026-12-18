# Copyright (C) 2026 David L. F. Gaden.
"""Framework hooks for ParaView execution, evidence and native inspection."""
import copy
import json
from pathlib import Path
from schemaxis.errors import fail
from schemaxis.core.faults import SchemaxisError


def verifyAttempt(directory, expected):
    directory = Path(directory)
    # Reuse the full authored-vs-lowered/time-selection verification, not just hashes.
    from schemaxis.pipeline import DefinitionGraph
    from .job import verify_receipt
    from .publication import scenes
    saved = json.loads((directory/'plan.json').read_text())
    master = DefinitionGraph(json.loads((directory/'input.json').read_text()), saved['pipeline']['declarations'])
    receipt = verify_receipt(directory, master, scenes(master))
    from schemaxis.documents import resolve_document
    effective, _ = resolve_document(copy.deepcopy(expected))
    if isinstance(effective.get('times'), dict):
        from schemaxis.core.times import resolve_times
        inspection = json.loads((directory/'inspection.json').read_text())
        effective['times'] = list(resolve_times(effective['times']['select'], inspection['times']).values)
    if DefinitionGraph(effective, saved['pipeline']['declarations']).to_dict()['digest'] != master.to_dict()['digest']:
        fail('VERIFICATION_FAILED', 'attempt plan differs from authored input', str(directory))
    _verify_scheduler(directory, master, receipt)
    return receipt


def _verify_scheduler(directory, master, receipt):
    """Apply the same publication checks to console, scheduled and serial workflow results."""
    try:
        path = directory/'submission.json'
        submission = json.loads(path.read_text()) if path.exists() else {}
        if 'schedulerRecord' in submission or (directory/'scheduler').exists():
            from .studio_batch import verify as verify_scheduled
            verify_scheduled(directory, submission, master.document, receipt)
    except (OSError, KeyError, IndexError, TypeError, ValueError) as error:
        fail('VERIFICATION_FAILED', 'Missing or malformed scheduler evidence: ' + str(error), str(directory))


def compatibility(directory, receipt):
    """Report retained runtime identity against profiles without changing verification.

    Earlier receipts lack ``runtimeIdentity`` and report ``absent``. Profile data
    faults are reported, not raised, so evidence checks keep their own outcome.
    """
    directory = Path(directory)
    from schemaxis.compatibility import assess
    from schemaxis_adaptors.paraview.versions import release_support
    try:
        submission = json.loads((directory/'submission.json').read_text())
        authored = json.loads((directory/'authored.json').read_text())
        mode = 'mpi' if receipt.get('ranks', 1) > 1 else 'serial'
        report = assess('paraview', receipt.get('runtimeIdentity'), route=authored.get('version'),
                        mode=mode, probed=submission.get('interpreter', {}).get('version'))
        if report['profile']['status'] in ('observed', 'unsupported', 'unqualified'):
            report['releaseAdmission'] = release_support(report['observed']['version'], mode)
        if 'execution' in submission:
            report['execution'] = submission['execution']
        return report
    except SchemaxisError as error:
        return {'fault': error.fault.to_dict()}
    except (OSError, ValueError, TypeError, AttributeError) as error:
        return {'fault': {'code': 'COMPATIBILITY_UNAVAILABLE', 'message': str(error)}}


def verify(directory):
    try:
        return _verify(directory)
    except SchemaxisError:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
        fail('VERIFICATION_FAILED', 'Missing or malformed native evidence: ' + str(error), str(directory))


def _verify(directory):
    directory = Path(directory)
    receipt = verifyAttempt(directory, json.loads((directory/'authored.json').read_text()))
    submission = json.loads((directory/'submission.json').read_text())
    return {'verified': True, 'artifacts': len(receipt['artifacts']),
            'runtime': submission['interpreter'],
            'compatibility': compatibility(directory, receipt)}


def reusableInputs(document):
    from .job import plan
    if isinstance(document.get('times'), dict):
        return None
    master, scenes, _ = plan(document)
    active = {node for scene in scenes for node in scene['selection']['order']}
    # Companion files, case directories and writer resources need provider-specific manifests.
    generators = {'sphere', 'box', 'cone', 'cylinder', 'disk', 'plane', 'line', 'pointSource', 'wavelet'}
    for node in active:
        declaration = master.nodes[node]
        if not declaration['inputs'] and declaration['filter'] not in generators:
            return None
        options = declaration['options']
        if any(any(token in key.lower() for token in ('file', 'path', 'directory')) for key in options):
            return None
    paths = []

    return {}


# Captured-input reader policy. Self-contained readers open only the selected
# member. Referencing readers follow XML piece references, which must stay inside
# an explicit directory or file-set snapshot (see input_closure.xml_closure). The
# OpenFOAM reader opens case siblings, so it requires a whole case directory whose
# reader-openable members are within an include-free lexical subset.
_SELF_CONTAINED = {'readSurface', 'readUnstructuredGrid', 'readImageData', 'readStructuredGrid',
                   'readRectilinearGrid', 'readSTL', 'readPLY'}
_REFERENCING = {'readMultiBlock', 'readParallelPolyData', 'readParallelUnstructuredGrid'}


def capturedInputSchema(schema, reference):
    """Admit ``reference`` at exactly the reader positions acceptResource handles."""
    def literal(node):
        while 'anyOf' in node and 'type' not in node:
            node = node['anyOf'][0]
        return node

    def strings(node):
        while 'anyOf' in node:
            if node['anyOf'][0].get('type') == 'string':
                return node['anyOf']
            node = node['anyOf'][0]
        fail('INVALID_SCHEMA', 'reader path has no literal string position', 'capturedInputSchema')
    for reader in sorted(_SELF_CONTAINED | _REFERENCING | {'foam'}):
        options = schema['$defs'].get('options-' + reader)
        if options is None:
            continue
        properties = literal(options)['properties']
        target = literal(properties['files'])['items'] if reader != 'foam' else properties['file']
        strings(target).append(reference)


def acceptResource(document, pointer, resource):
    parts = pointer.split('/')[1:]
    nodes = document.get('nodes')
    node = (nodes[int(parts[1])] if len(parts) >= 4 and parts[0] == 'nodes' and parts[1].isdigit()
            and isinstance(nodes, list) and int(parts[1]) < len(nodes) and parts[2] == 'options' else None)
    reader = node.get('filter') if isinstance(node, dict) else None
    option = parts[3:] if node is not None else []
    if resource['member'] is None:
        fail('UNSUPPORTED_RESOURCE', 'ParaView readers need an explicit member file in the snapshot', pointer)
    if reader in _SELF_CONTAINED and len(option) == 2 and option[0] == 'files':
        return {'reader': reader, 'scope': 'selected member only'}
    if reader in _REFERENCING and len(option) == 2 and option[0] == 'files':
        if resource['kind'] == 'file':
            fail('UNSUPPORTED_RESOURCE', reader + ' follows piece references; adopt an explicit directory or file set',
                 pointer, kind='file')
        from .input_closure import xml_closure
        try:
            referenced = xml_closure(reader, resource['path'], resource['data'], resource['files'])
        except SchemaxisError as error:
            fail('UNSUPPORTED_RESOURCE', 'piece references are not a closed, supported captured VTK XML set',
                 pointer, reason=error.fault.message, reference=error.fault.location,
                 details=dict(error.fault.observed))
        return {'reader': reader, 'scope': 'member and its closed, type-checked VTK XML references',
                'referencedMembers': referenced}
    if reader == 'foam' and option == ['file']:
        if resource['kind'] != 'directory':
            fail('UNSUPPORTED_RESOURCE', 'the OpenFOAM reader opens case siblings; adopt the case as a directory',
                 pointer, kind=resource['kind'])
        from .input_closure import foam_closure
        try:
            scan = foam_closure(resource['member'], resource['data'], resource['files'])
        except SchemaxisError as error:
            fail('UNSUPPORTED_RESOURCE', 'OpenFOAM case input is outside the supported include-free subset',
                 pointer, reason=error.fault.message, reference=error.fault.location,
                 details=dict(error.fault.observed))
        return {'reader': reader, 'scope': 'captured case directory; reader-openable members scanned '
                'and refused if any could include or expand outside content', **scan}
    fail('UNSUPPORTED_RESOURCE', 'this ParaView option does not accept captured inputs', pointer, filter=reader)


def query(document):
    from schemaxis.schema import expand_input
    expanded = expand_input(document)
    nodes = expanded.get('nodes', [])
    if not isinstance(nodes, list) or any(not isinstance(n, dict) or not isinstance(n.get('filter'), str) for n in nodes):
        fail('INVALID_DOCUMENT', 'nodes require declared filter names')
    names = {n['filter'] for n in nodes}
    for scene in expanded.get('scenes', []):
        for export in scene.get('exports', []):
            if isinstance(export, dict) and isinstance(export.get('writer'), str):
                names.add(export['writer'])
                reader = export.get('readback')
                if isinstance(reader, dict) and isinstance(reader.get('operation'), str): names.add(reader['operation'])
    return names, {}


def inspectionSetup(document, locations):
    from .job import plan
    from schemaxis.adaptors.paraview.mvp.runners import require_paraview, PARAVIEW_OFFSCREEN
    return plan(document)[0], require_paraview(locations.get('paraview', locations.get('roots'))), PARAVIEW_OFFSCREEN


def nativeInspection(document):
    from .job import plan
    from .native import ParaViewBackend
    return plan(document)[0], ParaViewBackend()


def extentsSetup(document, locations):
    """Plan a document that may publish nothing, and find the application that loads its extents."""
    from schemaxis.pipeline import DefinitionGraph
    from schemaxis.adaptors.paraview.filters import catalogue
    from schemaxis.adaptors.paraview.mvp.runners import require_paraview, PARAVIEW_OFFSCREEN
    master = DefinitionGraph(document, catalogue())
    return master, require_paraview(locations.get('paraview', locations.get('roots'))), PARAVIEW_OFFSCREEN


def extentsTimes(document, locations, timeout, directory):
    """Resolve the named source's stored times without executing publications."""
    from tempfile import TemporaryDirectory

    from schemaxis.artifacts import runtime_archive
    from schemaxis.dispatch import SubprocessRunner
    from .job import inspect_times, inspection_plan
    from .mvp.runners import PARAVIEW_OFFSCREEN, require_paraview

    time_request = document['times']
    source = next((node for node in document['nodes'] if node['id'] == time_request.get('source')), None)
    if source is None or source.get('inputs'):
        fail('INVALID_TIME_SOURCE', 'time selection requires a source without connected inputs', '$.times.source')
    master, _, _ = inspection_plan({**document, 'nodes': [source], 'scenes': []}, draft=True)
    interpreter = require_paraview(locations.get('paraview', locations.get('roots')))
    directory = Path(directory).absolute()
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='times-', dir=directory) as scratch:
        scratch = Path(scratch)
        archive = scratch / 'runtime.zip'
        archive.write_bytes(runtime_archive())
        runner = SubprocessRunner(interpreter, scratch, arguments=PARAVIEW_OFFSCREEN, timeout=timeout)
        prefix = f'import sys, json\nsys.path.insert(0, {str(archive)!r})\n'
        return list(inspect_times(runner, prefix, master, time_request, scratch).values)


def nativeExtents(document, initialise=True):
    from schemaxis.pipeline import DefinitionGraph
    from schemaxis.adaptors.paraview.filters import catalogue
    from .native import ParaViewBackend
    return DefinitionGraph(document, catalogue()), ParaViewBackend()


def nativeRelabel(backend, handle, old, new):
    """Declared safe resident relabel: ParaView renames the source registration in place."""
    return backend.relabel(handle, old, new)


def verifyLegacy(target, effective, outcome, identity):
    from schemaxis.pipeline import DefinitionGraph
    from .job import verify_receipt
    from .publication import scenes
    saved = json.loads((target / 'plan.json').read_text())
    master = DefinitionGraph(json.loads((target / 'input.json').read_text()), saved['pipeline']['declarations'])
    receipt = verify_receipt(target, master, scenes(master))
    _verify_scheduler(target, master, receipt)
    # Recompile authored input to check retained effective settings. Native
    # inspection is recorded separately when a source-time selector is used.
    if isinstance(effective.get('times'), dict):
        selection = json.loads((target / 'time-selection.json').read_text())
        from schemaxis.core.times import resolve_times
        inspection = json.loads((target / 'inspection.json').read_text())
        resolved_times = resolve_times(effective['times']['select'], inspection['times'])
        if resolved_times.to_dict() != selection:
            fail('VERIFICATION_FAILED', 'time-selection evidence differs from requested selector', identity)
        effective['times'] = list(resolved_times.values)
    expected = DefinitionGraph(effective, saved['pipeline']['declarations'])
    if expected.to_dict()['digest'] != master.to_dict()['digest'] or outcome.get('planDigest') != master.to_dict()['digest']:
        fail('VERIFICATION_FAILED', 'operation plan differs from authored workflow', identity)
    return receipt


def liveGraph(document):
    from schemaxis.live_transport import fault
    from .job import plan
    master, scenes, _ = plan(document)
    if len(scenes) != 1:
        fault('UNSUPPORTED_LIVE_INPUT', 'Live mode requires exactly one scene')
    scene = scenes[0]
    if scene.get('text'):
        # Live previews tessellate datasets with a neutral style; text overlays
        # are published only by batch images.
        fault('UNSUPPORTED_LIVE_INPUT', 'Live mode does not show text annotations; publish them as batch images',
              nodes=scene['text'])
    selection = master.select(scene['selection']['roots'])
    visible = list(dict.fromkeys([*scene['visible'], *scene['geometry']]))
    return master, selection, scene, visible


def identityGeometry(objects, steps, budget=None):
    """Project ParaView's logical and composite-leaf IDs, preserving all mesh data."""
    import copy
    from schemaxis.errors import fail
    result = []
    if not isinstance(objects, list):
        fail('INVALID_GEOMETRY', 'ParaView identity projection needs an object array')
    for original in objects:
        item = original
        node = item.get('node')
        if not isinstance(node, str) or item.get('label') != node:
            fail('NATIVE_DIVERGENCE', 'Geometry labels do not match the declared node identity')
        identity = item.get('id')
        suffix = '' if identity == node else '/block/' + str(item.get('block'))
        if identity != node + suffix:
            fail('INVALID_GEOMETRY', 'Geometry identity is not its node or declared composite block')
        for old, new in steps:
            if node == old:
                node = new
        identity = node + suffix
        if budget is not None:
            # Reserve repeated escaped identities before allocating the collection.
            for value in (identity, node, node): budget.add(value)
        item = copy.deepcopy(original)
        item.update(node=node, label=node, id=identity)
        result.append(item)
    if len({item['id'] for item in result}) != len(result):
        fail('IDENTITY_COLLISION', 'Projected geometry identities collide')
    return result
