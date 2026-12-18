# Copyright (C) 2026 David L. F. Gaden.
"""ParaView document checking and outputs (layer 3). Its operations are declared
as data in the `vocabulary` folder, one entry each:
the ParaView class, what the operation means, how a user would search for it, its inputs
and its options, each option with its type and the ParaView property it sets. This file
checks a document against those declarations and never starts ParaView; `inside.py`
carries the same declarations out.

    {"version": "schemaxis/1",
     "time": 0.8,                      (or "latest", or "first": of the times stored; or several)
     "nodes": [{"id": "case", "filter": "readOpenFOAM",
                "options": {"file": "coupe/coupe.foam", "cellArrays": ["U", "p"]}},
               {"id": "cut", "filter": "slice", "inputs": {"input": "case"},
                "options": {"origin": [0, 0.5, 1], "normal": [0, 1, 0]}},
               {"id": "integral", "filter": "integrate", "inputs": {"input": "cut"}}],
     "scenes": [{"id": "picture", "geometry": ["cut"], "colour": "U",
                 "camera": {"direction": [0, 1, 0], "up": [0, 0, 1]}}]}

Each scene gives an image named after it. Its vocabulary describes the display style,
colour field, map and range, legend, camera and image size. A bare `colour` names a cell
field. A `camera` looks along `direction` and fits what the scene shows.

A node whose operation writes, such as `integrate`, gives a file named after it. An
explicit `exports` entry names an input node and saves its data in the selected format.

A `time` may select several of the times stored: "all", {"latest": 3}, {"first": 3},
{"values": [0.5, 1]}, {"valueRange": [0.5, 1]}, {"indices": [0, 2]} or {"indexRange": [0, 2]}.
That is a sweep inside the stage, one job for each time, taken from the time folders of the
OpenFOAM cases the document reads. A time asked for by value takes the nearest stored.

An operation declaration may have `fixed` properties, the file it `writes` and a
`layout` for readers whose inputs include files alongside the one they are given.
An operation with `allTimes` reads every time from its inputs.
The contents of every file a reader needs form part of the job's identity.
"""
import glob
import json
import math
import os
import re
from functools import partial
from xml.etree import ElementTree

from schemaxis_core import Fault, Late
from schemaxis_core.expr.values import BOOLEAN, JSON, SCALAR, STRING, UNKNOWN
from schemaxis_core.lookup import lates
from schemaxis_core.schemas import array, node, options, record, ref, value, variants

from .headers import inspect_sample
from .versions import package_version, release_support, versions_for
from .. import Application, filters, keys, node_list, node_operations, nodes, text
from ..native import select as select_native


def files(value, location, series=False):
    if not isinstance(value, list) or not value or (not series and len(value) != 1):
        size = 'one or more files' if series else 'one file'
        raise Fault('INVALID_OPTION', f'files is a list of {size}', location)
    for index, path in enumerate(value):
        text(path, f'{location}/{index}')


def names(value, location):
    if not isinstance(value, (list, Late)) or isinstance(value, list) and not value:
        raise Fault('INVALID_OPTION', 'this option is a list of names', location)
    for index, name in enumerate(value if isinstance(value, list) else []):
        text(name, f'{location}/{index}')


MOMENTS = {'latest': max, 'first': min}    # a time asked for by where it stands among those stored


def scalar(value, location, wanted='this option is a number'):
    if not isinstance(value, Late) and type(value) not in (int, float):
        raise Fault('INVALID_OPTION', wanted, location)


def boolean(value, location):
    """Check a switch before the application starts."""
    if type(value) is not bool and not (isinstance(value, Late) and value.type in (BOOLEAN, UNKNOWN)):
        raise Fault('INVALID_OPTION', 'this option is true or false', location)


def integer(value, location):
    """Check a whole number before the application starts."""
    if type(value) is not int and not (isinstance(value, Late) and value.type in (SCALAR, UNKNOWN)):
        raise Fault('INVALID_OPTION', 'this option is an integer', location)


def choice(value, location, choices):
    """Check a value against the choices on the declaration."""
    if isinstance(value, Late) and value.type in (STRING, UNKNOWN):
        return
    if value not in choices:
        raise Fault('INVALID_OPTION', 'this option must be one of the available choices', location, available=choices)


def field(value, location):
    """Check the association and name of a ParaView field."""
    if isinstance(value, Late) and value.type in (JSON, UNKNOWN):
        return
    if not isinstance(value, list) or len(value) != 2:
        raise Fault('INVALID_OPTION', 'this option is [association, name]', location)
    choice(value[0], location + '/0', ('POINTS', 'CELLS'))
    text(value[1], location + '/1')


def sequence(value, location, item, size=None):
    """Check a non-empty list of values, optionally with a fixed length."""
    if isinstance(value, Late):
        return
    if not isinstance(value, list) or not value or size is not None and len(value) != size:
        expected = f'a list of {size} values' if size is not None else 'a non-empty list'
        raise Fault('INVALID_OPTION', f'this option is {expected}', location)
    for index, part in enumerate(value):
        item(part, f'{location}/{index}')


def vector(value, location):
    if not isinstance(value, (list, Late)) or isinstance(value, list) and len(value) != 3:
        raise Fault('INVALID_OPTION', 'this option is three numbers', location)
    for index, part in enumerate(value if isinstance(value, list) else []):
        scalar(part, f'{location}/{index}')


def colour(value, location):
    """Check a cell field name or an explicit field and association."""
    if isinstance(value, list) or isinstance(value, Late) and value.type == JSON:
        field(value, location)
    else:
        text(value, location)


def camera(value, location):
    """Check the look direction and up direction of a fitted camera."""
    if not isinstance(value, dict) or set(value) != {'direction', 'up'}:
        raise Fault('INVALID_OPTION', 'a camera has a direction and an up vector', location)
    for part in ('direction', 'up'):
        vector(value[part], f'{location}/{part}')


def size(value, location):
    """Check the two positive pixel dimensions of a scene."""
    sequence(value, location, integer, size=2)
    if isinstance(value, list) and any(type(part) is int and part <= 0 for part in value):
        raise Fault('INVALID_OPTION', 'image dimensions are positive', location)


SEVERAL = {    # A selection's check, the stored times it stands for and its literal shape.
    'latest': (integer, lambda stored, count: stored[-count:] if 0 < count <= len(stored) else [], ref('integer')),
    'first': (integer, lambda stored, count: stored[:count] if 0 < count <= len(stored) else [], ref('integer')),
    'values': (partial(sequence, item=scalar),
               lambda stored, wanted: [min(stored, key=lambda time: abs(time - one)) for one in wanted if stored],
               ref('numbers')),
    'valueRange': (partial(sequence, item=scalar, size=2),
                   lambda stored, ends: [time for time in stored if ends[0] <= time <= ends[1]], ref('range')),
    'indices': (partial(sequence, item=integer), lambda stored, places: [stored[place] for place in places],
                array(value(ref('integer')), 1)),
    'indexRange': (partial(sequence, item=integer, size=2), lambda stored, ends: stored[ends[0]:ends[1] + 1],
                   array(value(ref('integer')), 2, 2))}


def time_selection():
    """A single moment, or a selection by value or by position among the times stored."""
    selections = [record({key: value(shape)}, [key]) for key, (_, _, shape) in SEVERAL.items()]
    return value({'anyOf': [ref('number'), {'enum': [*MOMENTS, 'all']}, *selections]})


def several(asked):
    """Whether a document's time is a selection of several of the times stored."""
    return asked == 'all' or isinstance(asked, dict)


def select(asked, stored, location):
    """The times a selection stands for among those stored. Asking for more than is stored is a fault."""
    stored = sorted(stored)
    try:
        chosen = stored if asked == 'all' else [SEVERAL[form][1](stored, given) for form, given in asked.items()][0]
    except IndexError:
        chosen = []
    if not chosen:
        raise Fault('TIMES_NOT_STORED', f'this selection asks for times that are not among the {len(stored)} stored',
                    location, stored=stored)
    return chosen


def cases(document):
    """The nodes that read an OpenFOAM case."""
    return [node for node in document['nodes'] if VOCABULARY[node['filter']].get('layout') == 'openfoam']


def stored(root, options, *, follow_links=True):
    """The folders of an OpenFOAM case that hold its times (the case itself, or each processor
    folder of a decomposed case), each with the times it stores and the names of their folders."""
    detected = 'Decomposed Case' if os.path.isdir(os.path.join(root, 'processor0')) else 'Reconstructed Case'
    decomposed = options.get('caseType', detected) == 'Decomposed Case'
    parts = (sorted(glob.glob(os.path.join(glob.escape(os.fspath(root)), 'processor*'))) if decomposed else [root])
    return {part: stored_times(part, options.get('skipZero', True), follow_links) for part in parts
            if os.path.isdir(part) and (not decomposed or re.fullmatch(r'processor[0-9]+', os.path.basename(part)))}


def stored_times(part, skip_zero, follow_links=True):
    """Map each finite stored time to its directory name."""
    if not follow_links and os.path.islink(part):
        raise Fault('LIVE_DATA_UNSUPPORTED', 'inspection requires ordinary case directories')
    times = {}
    with os.scandir(part) as entries:
        for entry in entries:
            try:
                time = float(entry.name)
            except ValueError:
                continue
            if math.isfinite(time) and (time or not skip_zero) and entry.is_dir(follow_symlinks=follow_links):
                times[int(entry.name) if entry.name.isdecimal() else time] = entry.name
    return times


def declared():
    """Every operation, from every file in the vocabulary folder."""
    found = {}
    for path in sorted(glob.glob(os.path.join(os.path.dirname(__file__), 'vocabulary', '*.json'))):
        with open(path, encoding='utf-8') as handle:
            group = json.load(handle)
        if found.keys() & group.keys():
            raise ValueError(f'{path} declares again: {sorted(found.keys() & group.keys())}')
        found.update(group)
    return found


TYPES = {'text': text, 'file': text, 'files': files, 'names': names, 'number': scalar, 'vector': vector,
         'boolean': boolean, 'integer': integer, 'choice': choice, 'field': field,
         'numbers': partial(sequence, item=scalar), 'range': partial(sequence, item=scalar, size=2),
         'extent': partial(sequence, item=integer, size=6),
         'colour': colour, 'camera': camera, 'size': size}
READ = ('file', 'files')
VOCABULARY = declared()
SCENE_VOCABULARY = VOCABULARY.pop('$scene')
EXPORT_VOCABULARY = VOCABULARY.pop('$export')


def validator(spec):
    """Give a document option the check defined by its declaration."""
    check = TYPES[spec['type']]
    if spec['type'] == 'choice':
        return partial(check, choices=spec['choices'])
    if spec['type'] == 'files' and spec.get('series'):
        return partial(check, series=True)
    return check


FILTERS = filters(VOCABULARY, validator)
MULTIPLE = {name: tuple(port for port, native in operation.get('inputs', {}).items() if isinstance(native, dict))
            for name, operation in VOCABULARY.items()}
SCENE = {name: validator(spec) for name, spec in SCENE_VOCABULARY.items()}


def vtkxml_files(path, found):
    """The files named by a partitioned or composite VTK XML manifest."""
    if path in found:
        return
    found.add(path)
    if not os.path.exists(path) or not path.lower().endswith(('.pvtp', '.pvtu', '.pvti', '.pvtr', '.pvts',
                                                              '.vtm', '.vthb', '.pvd')):
        return
    try:
        elements = ElementTree.parse(path).iter()
    except ElementTree.ParseError as error:
        raise Fault('INVALID_INPUT', f'this VTK XML manifest could not be read: {error}', input=path) from None
    for element in elements:
        source = element.get('Source') if element.tag == 'Piece' else element.get('file')
        if source:
            vtkxml_files(os.path.abspath(os.path.join(os.path.dirname(path), source)), found)


def output_id(value):
    """Whether an identifier can name a file directly inside the job folder."""
    return isinstance(value, str) and bool(value) and not any(part in value for part in ('/', '\\', '\0'))


def sources(node):
    """The upstream node ids on all input ports."""
    for source in node.get('inputs', {}).values():
        yield from source if isinstance(source, list) else (source,)


NEED_COLOUR = ('colourMap', 'colourRange', 'legend')


class ParaView(Application):
    version = 'schemaxis/1'
    supported = versions_for('serial')
    parallel_versions = versions_for('mpi')
    variable, programs, flags = 'SCHEMAXIS_PARAVIEW', ('pvpython',), ('--force-offscreen-rendering',)

    def readiness(self, document, cache):
        """Report the admitted serial release and retain it on the run record."""
        site = select_native(self, self.candidates(), cache, details=True)
        return {**site, 'ranks': 1, 'adaptorVersion': package_version(),
                'compatibility': release_support(site['version'], 'serial')}

    def parallel(self, document, ranks, cache):
        """Launch one parallel server with the requested number of ranks."""
        from .parallel import selection
        return selection(self, document, ranks, cache)

    def skeleton(self):
        settings = options(SCENE_VOCABULARY)
        scene = record({'id': value(ref('text')), 'geometry': value(array(node(), 1)), **settings['properties']},
                       ['id', 'geometry', *settings['required']],
                       dependentRequired={name: ['colour'] for name in NEED_COLOUR})
        export = variants(EXPORT_VOCABULARY, 'format', {'id': ref('text'), 'input': node()}, inline=True)
        return record({'time': time_selection(), 'nodes': node_list(VOCABULARY),
                       'scenes': array(value(scene)), 'exports': array(export)}, ['nodes'], title='ParaView')

    def operations(self):
        yield from node_operations('paraview', VOCABULARY)
        for name, definition in EXPORT_VOCABULARY.items():
            yield {'adaptor': 'paraview', 'kind': 'export', 'name': name, 'definition': definition,
                   'collection': 'exports', 'fragment': {'id': '<output ID>', 'format': name, 'input': '<node ID>'}}
        for name, definition in SCENE_VOCABULARY.items():
            fragment = {'id': '<output ID>', 'geometry': ['<node ID>'], name: f'<{definition["type"]}>'}
            yield {'adaptor': 'paraview', 'kind': 'scene', 'name': name, 'definition': definition,
                   'collection': 'scenes', 'fragment': fragment}

    def live_nodes(self, document, location):
        """Named nodes in the current edit, including those with unfinished options."""
        entries = document.get('nodes')
        if not isinstance(entries, list):
            raise Fault('INVALID_DOCUMENT', 'nodes is a list', location + '/nodes')
        found = {}
        for index, entry in enumerate(entries):
            if isinstance(entry, dict) and isinstance(entry.get('id'), str):
                if entry['id'] in found:
                    raise Fault('INVALID_NODE', 'choose a unique node id', f'{location}/nodes/{index}/id')
                found[entry['id']] = index
        return found

    def inspect_reader(self, document, location, node, read, base, time):
        """Inspect just this reader, even while its downstream pipeline or time is unfinished."""
        named = self.live_nodes(document, location)
        if not isinstance(node, str) or node not in named:
            raise Fault('INVALID_NODE', 'choose an existing node', location + '/nodes', available=list(named))
        place = f'{location}/nodes/{named[node]}'
        operation = read(place + '/filter')
        if not isinstance(operation, str) or VOCABULARY.get(operation, {}).get('layout') != 'openfoam':
            raise Fault('LIVE_DATA_UNSUPPORTED', 'choose an OpenFOAM case reader', place)
        place += '/options'
        given = document['nodes'][named[node]].get('options', {})
        if isinstance(given, dict) and 'file' in given:
            given = {key: read(place + '/' + key) for key in ('file', 'caseType', 'skipZero') if key in given}
        elif given:
            given = read(place)
        if not isinstance(given, dict) or 'file' not in given:
            raise Fault('INVALID_OPTION', 'choose a case marker file', place + '/file')
        for key in ('file', 'caseType', 'skipZero'):
            if key in given:
                FILTERS[operation][0][key][0](given[key], place + '/' + key)
        marker = os.path.abspath(os.path.join(base, given['file']))
        if not os.path.isfile(marker) or os.path.islink(marker):
            raise Fault('INPUT_MISSING', 'choose an existing case marker file', place + '/file')
        parts = stored(os.path.dirname(marker), given, follow_links=False)
        return inspect_sample(parts, time, place + '/file')

    def bounds_document(self, document, location, node, read):
        """Follow just the selected pipeline backwards, reading at the original pointers."""
        named = self.live_nodes(document, location)
        if not isinstance(node, str) or node not in named:
            raise Fault('INVALID_NODE', 'choose an existing node', location + '/nodes', available=list(named))
        selected, needed = [], {node}
        for identity, index in reversed(named.items()):
            if identity in needed:
                entry = read(f'{location}/nodes/{index}')
                selected.append(entry)
                if isinstance(entry.get('inputs', {}), dict):
                    needed.update(source for source in sources(entry) if isinstance(source, str))
        result = {'version': self.version, 'nodes': selected[::-1]}
        if 'time' in document:
            result['time'] = read(location + '/time')
            if several(result['time']):
                self.check(result, location)
                raise Fault('LIVE_DATA_PENDING', 'choose a single time to inspect', location + '/time')
        return result

    def check(self, document, location):
        self.outputs(document, location)

    def outputs(self, document, location):
        keys(document, location, {'nodes', 'scenes', 'exports', 'time'})
        asked = document.get('time', 0)
        if isinstance(asked, dict) and len(asked) == 1 and set(asked) <= set(SEVERAL) and not any(lates(asked)):
            SEVERAL[next(iter(asked))][0](next(iter(asked.values())), location + '/time')
        elif not (isinstance(asked, str) and asked in (*MOMENTS, 'all')):
            scalar(asked, location + '/time', 'the time is a number, "latest", "first", or a selection of several: '
                   '"all", or one of ' + ', '.join(SEVERAL) + ' with what it takes')
        found = nodes(document, location, FILTERS, MULTIPLE)
        for index, (identity, node) in enumerate(found.items()):
            if 'writes' in VOCABULARY[node['filter']] and not output_id(identity):
                raise Fault('INVALID_NODE', 'a node that writes an output has a file name as its id',
                            f'{location}/nodes/{index}/id')
        outputs = {identity: {'path': identity + written['extension'], 'type': written['type']}
                   for identity, node in found.items() for written in [VOCABULARY[node['filter']].get('writes')]
                   if written}
        scenes = document.get('scenes', [])
        for index, scene in enumerate(scenes if isinstance(scenes, list) else [None]):
            place = f'{location}/scenes/{index}'
            if (not isinstance(scene, dict) or not {'id', 'geometry'} <= set(scene) <= {'id', 'geometry', *SCENE}
                    or not output_id(scene['id'])
                    or scene['id'] in outputs or not isinstance(scene['geometry'], list) or not scene['geometry']
                    or any(not isinstance(shown, str) or shown not in found for shown in scene['geometry'])):
                raise Fault('INVALID_SCENE', 'a scene has an id of its own, the nodes it shows as geometry, and '
                            'optionally a colour and a camera', place, available=sorted(found))
            for part in SCENE.keys() & scene.keys():
                SCENE[part](scene[part], f'{place}/{part}')
            if 'colour' not in scene and scene.keys() & NEED_COLOUR:
                raise Fault('INVALID_SCENE', 'choose a colour field to set its map, range or legend', place + '/colour')
            outputs[scene['id']] = {'path': scene['id'] + '.png', 'type': {'meaning': 'image', 'encoding': 'png'}}
        exports = document.get('exports', [])
        for index, export in enumerate(exports if isinstance(exports, list) else [None]):
            place = f'{location}/exports/{index}'
            if (not isinstance(export, dict) or not {'id', 'input', 'format'} <= set(export)
                    <= {'id', 'input', 'format', 'association'}
                    or not output_id(export['id']) or export['id'] in outputs
                    or not isinstance(export['input'], str) or export['input'] not in found):
                raise Fault('INVALID_EXPORT', 'an export has its own id, an input node, and a file format', place,
                            available=sorted(found))
            encoding = export['format']
            if not isinstance(encoding, str) or encoding not in EXPORT_VOCABULARY:
                raise Fault('INVALID_EXPORT', 'choose an export format', place + '/format',
                            available=sorted(EXPORT_VOCABULARY))
            declared_export = EXPORT_VOCABULARY[encoding]
            if 'association' in export:
                association = declared_export.get('options', {}).get('association')
                if association is None:
                    raise Fault('INVALID_EXPORT', 'only a CSV export selects a field association', place + '/association')
                validator(association)(export['association'], place + '/association')
            outputs[export['id']] = {'path': f'{export["id"]}.{encoding}', 'type': declared_export['output']}
        return outputs

    def shared_outputs(self, document):
        """A camera or style change alone cannot affect a table or a data export."""
        names = [node['id'] for node in document['nodes'] if 'writes' in VOCABULARY[node['filter']]]
        names.extend(export['id'] for export in document.get('exports', []))
        return {key: value for key, value in document.items() if key != 'scenes'}, names

    def selections(self, document, location, facts):
        """A selection of several times is a sweep inside the stage, one job for each time.
        The times are known before the run where every case read is an earlier stage's output
        that declares its `times`; otherwise they are found when the cases exist."""
        asked, known = document.get('time'), set()
        if not several(asked):
            return []
        if not cases(document):
            raise Fault('INVALID_OPTION', 'several times can be selected only where the document reads an OpenFOAM '
                        'case: the times of other files cannot be listed before ParaView reads them', location + '/time')
        for node in cases(document):
            declared = [facts(*need[1:]).get('times') for need in getattr(node['options']['file'], 'needs', ())
                        if need[0] == 'output']
            if len(declared) != 1 or declared[0] is None:
                return [('/time', 'time', None)]
            known.update(time for time in declared[0] if time or not node['options'].get('skipZero', True))
        return [('/time', 'time', select(asked, known, location + '/time'))]

    def selected(self, document, base, location):
        found = {time for node in cases(document) for times in stored(os.path.dirname(os.path.abspath(
            os.path.join(base, node['options']['file']))), node['options']).values() for time in times}
        return {'/time': select(document['time'], found, location + '/time')}

    def accepts(self, document, location):
        return [(f'{location}/nodes/{index}/options/{name}{suffix}', path, spec['accepts'])
                for index, node in enumerate(document['nodes']) for name, value in node.get('options', {}).items()
                for spec in [VOCABULARY[node['filter']]['options'][name]] if 'accepts' in spec
                for suffix, path in ([(f'/{part}', path) for part, path in enumerate(value)]
                                     if spec['type'] == 'files' else [('', value)])]

    def levels(self, document, location):
        """Policy 6, slowest first: a reader, the time, each filter from upstream to
        downstream, the colouring, the camera."""
        depth, found = {}, [(document.get('time'), 1)]
        for node in document['nodes']:
            depth[node['id']] = 1 + max((depth[source] for source in sources(node)), default=-1)
            found.append((node, depth[node['id']] and depth[node['id']] + 1))
        last = len(found) + 1
        found.extend((value, last + (part in ('camera', 'parallel', 'size')))
                     for scene in document.get('scenes', []) for part, value in scene.items() if part in SCENE)
        found.extend((export, last + 2) for export in document.get('exports', []))
        return found

    def files(self, document, base):
        """What a job reads: every file an option names. Of an OpenFOAM case that is its marker
        file, the mesh, and at the job's time the fields it asks for, including gzip files. A reader feeding
        a temporal filter supplies every time. When no fields are selected, read all."""
        found = {}
        all_times = set()
        for node in reversed(document['nodes']):
            if node['id'] in all_times or VOCABULARY[node['filter']].get('allTimes'):
                all_times.update(sources(node))
        for node in document['nodes']:
            operation, options = VOCABULARY[node['filter']], node.get('options', {})
            paths = [os.path.abspath(os.path.join(base, path)) for name, value in options.items()
                     if operation['options'][name]['type'] in READ
                     for path in (value if isinstance(value, list) else [value])]
            found.update({node['id'] + (f'/{index}' if index else ''): path for index, path in enumerate(paths)})
            layout = operation.get('layout')
            if layout == 'vtkxml':
                companions = set()
                for path in paths:
                    vtkxml_files(path, companions)
                for index, path in enumerate(sorted(companions - set(paths))):
                    found[f'{node["id"]}/piece/{index}'] = path
            if layout != 'openfoam':
                continue
            root = os.path.dirname(paths[0])
            for part, times in stored(root, options).items():
                asked = document.get('time')
                nearest = MOMENTS.get(asked) or (lambda stored: min(stored, key=lambda time: abs(time - asked)))
                chosen = ([times[nearest(times)]] if 'time' in document and node['id'] not in all_times and times
                          else sorted(times.values()))
                fields = options.get('cellArrays')
                names = ['polyMesh', *fields, *(name + '.gz' for name in fields)] if fields else ['.']
                wanted = [os.path.join('constant', 'polyMesh')] + [
                    os.path.join(time, name) for time in chosen for name in names]
                for path in (os.path.normpath(os.path.join(part, name)) for name in wanted):
                    if os.path.exists(path):
                        found[f'{node["id"]}/{os.path.relpath(path, root)}'] = path
        return found
