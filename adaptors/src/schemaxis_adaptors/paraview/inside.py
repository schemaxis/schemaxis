# Copyright (C) 2026 David L. F. Gaden.
"""Runs inside ParaView's Python (layer 2): one job's document becomes its tables and images.
Each image has metadata beside it: the camera, where the image's corners are in space,
and the displayed colour scale when available.
The operations are the ones declared in the `vocabulary` folder; nothing here names one.

What is open is kept from one job to the next where the document leaves it as it was: a
reader whose files have the same content, a filter on the same inputs, a view. A changed
option is set on the open filter. What a job writes depends only on its document and inputs.
Asked to release, it keeps the readers and what they have read and lets go of the rest."""
import glob
import json
import math
import os
import tempfile

from paraview import simple

VOCABULARY, READ = {}, ('file', 'files')
for group in sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vocabulary', '*.json'))):
    with open(group, encoding='utf-8') as handle:
        VOCABULARY.update(json.load(handle))
SCENE_VOCABULARY = VOCABULARY.pop('$scene')
EXPORT_VOCABULARY = VOCABULARY.pop('$export')
ASSOCIATIONS = {'POINTS': 'Point Data', 'CELLS': 'Cell Data'}
nodes = {}      # node id -> [what it is, its proxy, the options last set on it]
views = {}      # scene id -> [its view, {node id: how the view shows it}, whether it uses a preset]


def moment(asked):
    """The time a document asks for: a number, or the latest or the first of the times that
    what is open holds."""
    if not isinstance(asked, str):
        return asked
    stored = set()
    for _, proxy, _ in nodes.values():
        held = getattr(proxy, 'TimestepValues', None)
        stored.update([] if held is None else [held] if isinstance(held, float) else held)
    return (max if asked == 'latest' else min)(stored, default=0)


def foam_membership(given, fields, asked):
    """Observe the request's bindings and group selected payloads by stored time folder."""
    selected = set(fields) | {field + '.gz' for field in fields}
    found = {}
    for path in given:
        if os.path.basename(path) in selected:
            folder = os.path.basename(os.path.dirname(path))
            found.setdefault(('stored', folder, fields), set()).add(path)
    if fields and not found:
        found[('empty', None, fields)] = set()
    found[('request', asked, fields)] = set(given)
    return found


def foam_membership_changed(held, given, seen, observed):
    """Detect a changed stored payload set, even when a request binds no field there."""
    for scope, paths in observed.items():
        if scope in seen and seen[scope] != paths:
            return True
        kind, _, fields = scope
        if kind == 'empty' and any(path not in given and not os.path.exists(path) for path in held):
            return True
        if kind == 'stored' and ('empty', None, fields) in seen and paths.difference(held):
            return True
    return False


def prepare(document, inputs, *, live=False):
    """Keep or build a pipeline, refreshing changed input bindings for live requests."""
    wanted = {}
    for node in document['nodes']:
        operation, options = VOCABULARY[node['filter']], node.get('options', {})
        paths = [os.path.abspath(path) for name, value in options.items() if operation['options'][name]['type'] in READ
                 for path in (value if isinstance(value, list) else [value])]
        layout = operation.get('layout')
        if layout == 'vtkxml':
            roots = ('',)   # a manifest can name pieces outside its own directory
        else:
            roots = tuple(os.path.dirname(path) + os.sep if layout == 'openfoam' else path for path in paths)
        joined = node.get('inputs', {})
        upstream = [source for port in sorted(joined)
                    for source in (joined[port] if isinstance(joined[port], list) else [joined[port]])]
        case = foam_layout(paths[0], options) if layout == 'openfoam' else None
        given = {path: content for path, content in inputs.items() if path.startswith(roots)}
        observed = foam_membership(given, tuple(sorted(options.get('cellArrays', []))), document.get('time')) if case else {}
        wanted[node['id']] = [[node['filter'], sorted(options), paths, upstream, joined, case], given, observed]
    stale = []
    for identity, node in nodes.items():    # in the order they were made: a node's inputs come before it
        (known, held, seen), (read, given, observed) = node[0], wanted.get(identity, (None, {}, {}))
        changed = held != given if live else any(
            held.get(path, content) != content for path, content in given.items())
        changed = changed or foam_membership_changed(held, given, seen, observed)
        if known != read or set(stale) & set(known[3]) or changed:
            stale.append(identity)
        else:       # a reader holds every file it has been given so far
            node[0] = [known, {**held, **given}, {**seen, **observed}]
    for identity in stale[::-1]:
        for view, shown, _ in views.values():
            if identity in shown:
                hide_legend(shown.pop(identity), view)
        simple.Delete(nodes.pop(identity)[1])
    made = []
    for node in document['nodes']:
        identity, operation, options = node['id'], VOCABULARY[node['filter']], node.get('options', {})
        if identity not in nodes:
            nodes[identity] = [wanted[identity], create(node, operation, options), None]
            made.append(identity)
        proxy = nodes[identity][1]
        if nodes[identity][2] != options:
            for name, value in options.items():
                spec = operation['options'][name]
                if spec['type'] not in READ:
                    assign(proxy, spec['sets'], int(value) if spec['type'] == 'boolean' else value)
            nodes[identity][2] = options
    return made


def check_fields(document, time):
    """A filter may silently pass through its input if its selected field is absent."""
    for entry in document['nodes']:
        specs = VOCABULARY[entry['filter']]['options']
        for key, value in entry.get('options', {}).items():
            if specs[key]['type'] == 'field':
                source = nodes[entry['inputs']['input']][1]
                source.UpdatePipeline(time)
                association, name = value
                information = source.GetDataInformation()
                fields = (information.GetPointDataInformation() if association == 'POINTS'
                          else information.GetCellDataInformation())
                array = fields.GetArrayInformation(name)
                if array is None or array.GetIsPartial():
                    raise ValueError(f'{entry["id"]} needs {association} field {name!r} on the whole input')


def bounds(document, inputs, node):
    """Report the requested pipeline time and reject partial results on native errors."""
    from vtkmodules.vtkCommonCore import vtkLogger

    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, 'errors.log')
        vtkLogger.LogToFile(path, vtkLogger.TRUNCATE, vtkLogger.VERBOSITY_ERROR)
        try:
            header = os.path.getsize(path)
            made = prepare(document, inputs, live=True)
            time = moment(document.get('time', 0))
            check_fields(document, time)
            proxy = nodes[node][1]
            proxy.UpdatePipeline(time)
            limits = proxy.GetDataInformation().GetBounds()
        finally:
            vtkLogger.EndLogToFile(path)
        with open(path, 'rb') as handle:
            handle.seek(header)
            error = handle.read(1024)
        if error:
            raise ValueError('incomplete pipeline data: ' + error.decode(errors='replace'))
    lower, upper = limits[::2], limits[1::2]
    if not all(math.isfinite(value) for value in limits) or any(a > b for a, b in zip(lower, upper)):
        raise ValueError('this node has no finite bounds at the selected time')
    return {'bounds': {'min': lower, 'max': upper}, 'time': time, 'made': made}


def apply(document, folder, inputs, reused=()):
    """Render the scenes and write data outputs that the run does not already have."""
    print('made', prepare(document, inputs), flush=True)
    time = moment(document.get('time', 0))
    check_fields(document, time)
    for node in document['nodes']:
        writes = VOCABULARY[node['filter']].get('writes')
        if writes and node['id'] not in reused:
            identity = node['id']
            proxy = nodes[identity][1]
            proxy.UpdatePipeline(time)
            simple.SaveData(os.path.join(folder, identity + writes['extension']), proxy=proxy,
                            **writes.get('save', {}))
    for export in document.get('exports', []):
        if export['id'] in reused:
            continue
        proxy = nodes[export['input']][1]
        proxy.UpdatePipeline(time)
        encoding = export['format']
        path = os.path.join(folder, f'{export["id"]}.{encoding}')
        if encoding == 'csv':
            default = EXPORT_VOCABULARY['csv']['options']['association']['default']
            simple.SaveData(path, proxy=proxy, FieldAssociation=ASSOCIATIONS[export.get('association', default)],
                            AddMetaData=1)
        else:
            simple.SaveData(path, proxy=proxy, DataMode='Binary')
    scenes = {scene['id']: scene for scene in document.get('scenes', [])}
    slices = {node['id'] for node in document['nodes'] if node['filter'] == 'slice'}
    for identity in list(views):
        if identity not in scenes or views[identity][2] != ('colourMap' in scenes[identity]):
            view, shown, _ = views.pop(identity)
            for representation in shown.values():
                simple.Delete(representation)
            simple.Delete(view)
    for identity, scene in scenes.items():
        if identity not in views:
            views[identity] = [simple.CreateView('RenderView'), {}, 'colourMap' in scene]
        view, shown, _ = views[identity]
        pixels = scene.get('size', SCENE_VOCABULARY['size']['default'])
        view.ViewSize = pixels
        view.ViewTime = time
        for gone in [node for node in shown if node not in scene['geometry']]:
            hide_legend(shown[gone], view)
            simple.Hide(nodes[gone][1], view)
            del shown[gone]
        for node in scene['geometry']:
            if node not in shown:
                shown[node] = simple.Show(nodes[node][1], view)
        view.Update()       # the view now holds this job's data, which the colours and the camera are fitted to
        style([shown[node] for node in scene['geometry']], scene, view)
        view.CameraParallelProjection = int(scene.get('parallel', SCENE_VOCABULARY['parallel']['default']))
        if 'camera' in scene:
            view.CameraFocalPoint, view.CameraViewUp = [0, 0, 0], scene['camera']['up']
            view.CameraPosition = [-part for part in scene['camera']['direction']]
        else:
            view.ApplyIsometricView()
        bounds = [nodes[node][1].GetDataInformation().GetBounds() for node in scene['geometry']]
        view.ResetCamera(*[limit(box[index] for box in bounds) for index, limit in enumerate((min, max) * 3)])
        path = os.path.join(folder, identity + '.png')
        simple.SaveScreenshot(path, view, ImageResolution=pixels)
        camera = {'position': list(view.CameraPosition), 'focalPoint': list(view.CameraFocalPoint),
                  'up': list(view.CameraViewUp), 'parallel': bool(view.CameraParallelProjection),
                  'scale': float(view.CameraParallelScale), 'viewAngle': float(view.CameraViewAngle)}
        cut = nodes[scene['geometry'][0]][1] if len(scene['geometry']) == 1 and scene['geometry'][0] in slices else None
        metadata = {'artifact': {'kind': 'image'}, 'size': {'pixels': pixels}, 'viewTime': float(view.ViewTime),
                    'spatial': placed(camera, pixels, cut)}
        colour = displayed_colour(scene['geometry'], shown, view)
        if colour is not None:
            metadata['colour'] = colour
        with open(path + '.metadata.json', 'w', encoding='utf-8') as handle:
            json.dump(metadata, handle)


def displayed_colour(geometry, shown, view):
    """Describe the common native colour scale of the visible representations after rendering."""
    scale, coloured, legend = None, [], False
    for node in dict.fromkeys(geometry):
        representation = shown[node]
        association, name = representation.ColorArrayName
        if not representation.Visibility or not name:
            continue
        transfer = representation.LookupTable
        if not transfer:
            return None
        points = list(transfer.RGBPoints)
        if len(points) < 8:
            return None
        low, high = points[0], points[-4]
        if not math.isfinite(low) or not math.isfinite(high) or low >= high:
            return None
        current = (association, name, low, high)
        if scale is not None and current != scale:
            return None
        scale = current
        coloured.append(node)
        legend = legend or bool(representation.IsScalarBarVisible(view))
    if scale is not None:
        association, name, low, high = scale
        return {'association': association, 'name': name, 'range': [low, high], 'legend': legend, 'nodes': coloured}


def hide_legend(representation, view):
    """Hide the legend attached to the representation's previous field."""
    if representation.LookupTable:
        representation.SetScalarBarVisibility(view, False)


def style(representations, scene, view):
    """Show every node with the scene's style and one scale shared by its colour fields."""
    colour = scene.get('colour')
    mode = scene.get('representation', 'Surface' if colour else 'Surface With Edges')
    for representation in representations:
        hide_legend(representation, view)
        representation.SetRepresentationType(mode)
    if not colour:
        for representation in representations:
            representation.ColorArrayName = ['POINTS', '']
        return
    association, name = ('CELLS', colour) if isinstance(colour, str) else colour
    coloured, ranges = [], []
    for representation in representations:
        source = representation.Input
        fields = source.PointData if association == 'POINTS' else source.CellData
        array = fields.GetArray(name)
        if array is None:
            representation.ColorArrayName = ['POINTS', '']
            continue
        simple.ColorBy(representation, (association, name), separate=True)
        coloured.append(representation)
        ranges.append(array.GetRange(-1 if array.GetNumberOfComponents() > 1 else 0))
    if not coloured:
        raise ValueError(f'no displayed data has the {association} field {name!r}')
    low, high = scene.get('colourRange', (min(pair[0] for pair in ranges), max(pair[1] for pair in ranges)))
    for representation in coloured:
        transfer = representation.LookupTable
        transfer.AutomaticRescaleRangeMode = 'Never'
        if 'colourMap' in scene:
            transfer.ApplyPreset(scene['colourMap'], True)
        transfer.RescaleTransferFunction(low, high)
    if scene.get('legend', SCENE_VOCABULARY['legend']['default']):
        coloured[0].SetScalarBarVisibility(view, True)


def release():
    for view, shown, _ in views.values():
        for representation in shown.values():
            simple.Delete(representation)
        simple.Delete(view)
    views.clear()
    for identity in [identity for identity, node in nodes.items() if node[0][0][3]][::-1]:
        simple.Delete(nodes.pop(identity)[1])     # everything that has an input: made from what was read


def assign(proxy, path, value):
    """Set a ParaView property, which may belong to a part of the proxy (`SliceType.Origin`)."""
    *parts, last = path.split('.')
    for part in parts:
        proxy = getattr(proxy, part)
    setattr(proxy, last, value)


def create(node, operation, options):
    given = {}
    for name, native in operation.get('inputs', {}).items():
        source = node['inputs'][name]
        if isinstance(native, dict):
            given[native['sets']] = [nodes[identity][1] for identity in source]
        else:
            given[native] = nodes[source][1]
    for name, value in options.items():
        spec = operation['options'][name]
        if spec['type'] in READ:        # what a reader reads is given when it is made
            if operation.get('layout') == 'openfoam':
                given['CaseType'] = foam_type(os.path.abspath(value), options)
            given[spec['sets']] = [os.path.abspath(path) for path in value] if isinstance(value, list) \
                else os.path.abspath(value)
    proxy = getattr(simple, operation['native'])(registrationName=node['id'], **given)
    for path, value in operation.get('fixed', {}).items():
        assign(proxy, path, value)
    return proxy


def foam_type(path, options):
    """Choose the case layout in the same way when identifying and opening a reader."""
    decomposed = os.path.isdir(os.path.join(os.path.dirname(path), 'processor0'))
    return options.get('caseType', 'Decomposed Case' if decomposed else 'Reconstructed Case')


def foam_layout(path, options):
    """The case type and its time folders, which the reader discovers when opened."""
    kind = foam_type(path, options)
    root = os.path.dirname(path)
    if kind == 'Decomposed Case':
        root = os.path.join(root, 'processor0')
    return [kind, sorted(name for name in os.listdir(root) if os.path.isdir(os.path.join(root, name)))]


def unit(vector):
    length = math.sqrt(sum(value * value for value in vector))
    return [value / length for value in vector]


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def projected_slice(cut, camera, forward, distance, corners):
    """Intersect the four viewport edges with a single native slice plane."""
    if cut is None or cut.Crinkleslice:
        return None
    origin, normal = list(cut.SliceType.Origin), list(cut.SliceType.Normal)
    length = math.hypot(*normal)
    if not math.isfinite(length) or length == 0 or not all(map(math.isfinite, origin)):
        return None
    normal = [value / length for value in normal]
    projected = []
    for corner in corners:
        if camera['parallel']:
            start, direction = corner, forward
        else:
            start = camera['position']
            direction = unit([point - eye for point, eye in zip(corner, start)])
        denominator = sum(a * b for a, b in zip(direction, normal))
        if abs(denominator) < 1e-12:
            return None
        travel = sum((a - b) * n for a, b, n in zip(origin, start, normal)) / denominator
        if not math.isfinite(travel) or travel <= (-distance if camera['parallel'] else 0):
            return None
        point = [value + travel * axis for value, axis in zip(start, direction)]
        if not all(map(math.isfinite, point)):
            return None
        projected.append(point)
    return projected, {'origin': origin, 'normal': normal}


def placed(camera, pixels, cut=None):
    """Place image corners on the cut when each pixel edge has a forward intersection."""
    position, focal = camera['position'], camera['focalPoint']
    forward = unit([focal[index] - position[index] for index in range(3)])
    right = unit(cross(forward, camera['up']))
    up = cross(right, forward)
    distance = math.sqrt(sum((focal[index] - position[index]) ** 2 for index in range(3)))
    height = camera['scale'] if camera['parallel'] else distance * math.tan(math.radians(camera['viewAngle']) / 2)
    width = height * pixels[0] / pixels[1]
    corners = [[focal[index] + x * width * right[index] + y * height * up[index] for index in range(3)]
               for x, y in ((-1, 1), (1, 1), (1, -1), (-1, -1))]
    plane = {'origin': list(focal), 'normal': forward}
    mapping = 'camera-focal-plane'
    projection = projected_slice(cut, camera, forward, distance, corners)
    if projection is not None:
        corners, plane = projection
        mapping = 'pixel-edge-rays-to-slice-plane'
    return {'state': 'known', 'frame': 'native-world', 'units': 'unknown', 'mapping': mapping,
            'pixelOrigin': 'top-left', 'rowDirection': 'down',
            'cornerOrder': ['top-left', 'top-right', 'bottom-right', 'bottom-left'], 'corners': corners,
            'plane': plane, 'camera': camera}
