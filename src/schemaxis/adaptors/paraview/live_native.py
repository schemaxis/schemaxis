# Copyright (C) 2026 David L. F. Gaden.
"""Trusted serial builtin ParaView worker. Native imports remain process-local."""
import math
import os
from pathlib import Path
import xml.etree.ElementTree as ET
from schemaxis.live_runtime import GraphWorker, MAX_FACES, MAX_VERTICES
from schemaxis.live_transport import fault, serve
from schemaxis.core.faults import SchemaxisError


def leaves(data):
    """Yield the native flat index, name if present, and dataset of each leaf."""
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet

    if data.IsA('vtkCompositeDataSet'):
        iterator = data.NewIterator()
        iterator.SkipEmptyNodesOn()
        if hasattr(iterator, 'VisitOnlyLeavesOn'):
            iterator.VisitOnlyLeavesOn()
        iterator.InitTraversal()
        while not iterator.IsDoneWithTraversal():
            leaf = iterator.GetCurrentDataObject()
            if leaf is not None:
                name = iterator.GetCurrentMetaData().Get(vtkCompositeDataSet.NAME()) if iterator.HasCurrentMetaData() else None
                yield str(iterator.GetCurrentFlatIndex()), name, leaf
            iterator.GoToNextItem()
    else:
        yield '0', None, data


class Worker(GraphWorker):

    provider = 'paraview'

    def dispatch(self, command, args):
        if command not in ('inspect', 'prepare-input'):
            return super().dispatch(command, args)
        if self.active is not None:
            fault('SESSION_BUSY', 'Inspect in a separate worker to preserve the displayed preview')
        if command == 'prepare-input':
            from .studio_native import prepare_input
            return prepare_input(args['document'], args['node'])
        from schemaxis.pipeline import DefinitionGraph, RuntimeClosure, digest
        from .filters import catalogue
        from .studio import inspection_document
        from vtkmodules.vtkCommonCore import vtkIndent
        master = DefinitionGraph(inspection_document(args['document'], args['node']), catalogue())
        active = RuntimeClosure(master, self.backend())
        try:
            active.activate([args['node']])
            active.apply(next(active.selection.visits()))
            return inspect_resident(active, args['node'], port=args['port'], geometry=args.get('geometry', False))
        finally:
            active.close()

    def backend(self):
        from .native import ParaViewBackend
        return ParaViewBackend()

    def reset_native(self):
        from paraview import simple
        simple.ResetSession()

    def present(self, prepared):
        pass  # Companion renders geometry; native rendering is requested explicitly.

    def object_ids(self):
        return [{'id': identity, 'label': self.active.backend.sm.ProxyManager().GetProxyName('sources', obj.SMProxy) or identity,
                 'nativeId': str(obj.SMProxy.GetGlobalIDAsString())}
                for identity, obj in self.active.handles.items()]

    def geometry(self, *, port=0, skip_unsupported=False):
        from vtkmodules.vtkFiltersGeometry import vtkDataSetSurfaceFilter
        from vtkmodules.vtkFiltersCore import vtkTriangleFilter
        from vtkmodules.vtkCommonCore import vtkIdTypeArray
        objects, face_count, vertex_count = [], 0, 0
        for identity in self.prepared[3]:
            proxy = self.active.handles[identity]
            data = self.active.backend.fetch(self.active.backend.output_port(proxy, port))
            label = self.active.backend.sm.ProxyManager().GetProxyName('sources', proxy.SMProxy) or identity
            composite = data.IsA('vtkCompositeDataSet')
            for block, name, leaf in leaves(data):
                if not leaf.IsA('vtkDataSet'):
                    if skip_unsupported:
                        continue
                    fault('UNSUPPORTED_GEOMETRY', 'Live tessellation requires dataset leaves', node=identity,
                          nativeType=leaf.GetClassName())

                surface_filter = vtkDataSetSurfaceFilter()
                surface_filter.SetInputData(leaf)
                surface_filter.Update()
                surface = surface_filter.GetOutput()
                face_count += surface.GetNumberOfCells()
                if face_count > MAX_FACES or surface.GetNumberOfPoints() > MAX_VERTICES:
                    fault('LIVE_LIMIT', 'Native surface exceeds live tessellation budget')
                ids = vtkIdTypeArray()
                ids.SetName('__schemaxis_live_face')
                ids.SetNumberOfTuples(surface.GetNumberOfCells())
                for index in range(surface.GetNumberOfCells()):
                    ids.SetValue(index, index)
                surface.GetCellData().AddArray(ids)
                triangulate = vtkTriangleFilter()
                triangulate.SetInputData(surface)
                triangulate.PassVertsOff()
                triangulate.PassLinesOff()
                triangulate.Update()
                triangles = triangulate.GetOutput()
                original = triangles.GetCellData().GetArray('__schemaxis_live_face')
                faces, maps = {}, {}
                for index in range(triangles.GetNumberOfCells()):
                    cell = triangles.GetCell(index)
                    if cell.GetNumberOfPoints() != 3:
                        fault('UNSUPPORTED_GEOMETRY', 'Native surface did not triangulate')
                    face_id = int(original.GetValue(index))
                    face = faces.setdefault(face_id, {'id': 'Face' + str(face_id), 'vertices': [], 'triangles': []})
                    mapping = maps.setdefault(face_id, {})
                    triangle = []
                    for corner in range(3):
                        point = cell.GetPointId(corner)
                        if point not in mapping:
                            mapping[point] = len(face['vertices'])
                            face['vertices'].append(list(triangles.GetPoint(point)))
                            vertex_count += 1
                        triangle.append(mapping[point])
                    face['triangles'].append(triangle)
                    if vertex_count > MAX_VERTICES:
                        fault('LIVE_LIMIT', 'Tessellation exceeds live vertex budget')
                edges = []
                for index in range(surface.GetNumberOfCells()):
                    cell = surface.GetCell(index)
                    if cell.GetCellDimension() == 1:
                        points = [list(surface.GetPoint(cell.GetPointId(i))) for i in range(cell.GetNumberOfPoints())]
                        vertex_count += len(points)
                        if vertex_count > MAX_VERTICES:
                            fault('LIVE_LIMIT', 'Edges exceed live vertex budget')
                        edges.append({'id': 'Edge' + str(index), 'points': points})
                objects.append({'id': identity + '/block/' + block if composite else identity,
                                'node': identity, 'label': (name or 'Block ' + block) if composite else label, 'block': block,
                                'faces': list(faces.values()), 'edges': edges})
        return objects

    def image(self, path):
        from .publication import Renderer, style
        from schemaxis.camera import camera_values
        boxes = [self.active.observations[n]['bounds'] for n in self.prepared[3]
                 if self.active.observations[n].get('points')]
        if not boxes:
            fault('EMPTY_SCENE', 'Cannot frame an empty live scene')
        bounds = [min(b[i] for b in boxes) if i % 2 == 0 else max(b[i] for b in boxes) for i in range(6)]
        renderer = Renderer(self.active.backend)
        try:
            renderer.prepare(self.active.handles, {n: style({}, n) for n in self.prepared[3]},
                             time=self.active.last_time)
            return {**renderer.write(path, {'size': [640, 480]},
                                     camera_values({'direction': [1, -1, 1]}, 'live.camera'), bounds),
                    'scope': 'live geometry preview with fixed camera and neutral surface style'}
        finally:
            renderer.close()

    def save(self, path):
        from paraview import simple
        metadata = self.save_metadata()
        metadata['runtime'] = str(simple.GetParaViewVersion())
        dependencies = []
        for identity, values in self.active.values.items():
            for option in ('file', 'files'):
                if option not in values:
                    continue
                native = values[option] if isinstance(values[option], list) else [values[option]]
                dependencies.append({'node': identity, 'option': option, 'nativeValues': native,
                                     'files': [str(Path(p).absolute()) for p in native], 'copied': False})
        simple.SaveState(str(path))
        root = ET.parse(path).getroot()
        state = root if root.tag == 'ServerManagerState' else root.find('ServerManagerState')
        if state is None:
            fault('VERIFICATION_FAILED', 'Saved ParaView state has no server-manager state')
        ids = {node.get('id') for node in state.findall('Proxy')}
        expected = {str(obj.SMProxy.GetGlobalIDAsString()) for obj in self.active.handles.values()}
        if not expected.issubset(ids):
            fault('VERIFICATION_FAILED', 'Saved ParaView state is missing live pipeline proxies')
        return self.save_receipt(path, {'kind': 'state', 'format': 'pvsm', 'verified': True,
            'verificationScope': 'state XML structure and live proxy identity membership; dataset reload is not independently verified',
            'externalDependencies': dependencies, 'datasetsCopied': False, 'workingDirectory': os.getcwd(),
            'dependencyScope': 'declared file/files references only; sidecars, case directories and transitive dataset dependencies are not copied or exhaustively enumerated',
            'portable': False}, metadata)


def start(directory, parent_pid=None, parent_start=None):
    from paraview import simple, servermanager
    from vtkmodules.vtkParallelCore import vtkMultiProcessController
    controller = vtkMultiProcessController.GetGlobalController()
    if servermanager.ActiveConnection.IsRemote() or (controller and controller.GetNumberOfProcesses() != 1):
        fault('UNSUPPORTED_EXECUTION', 'Live ParaView requires a serial builtin connection')
    serve(directory, Worker(), parent_pid=parent_pid, parent_start=parent_start)


def inspect_resident(active, node, port=0, geometry=False):
    """Read assembly metadata and optional display geometry without unloading data."""
    from vtkmodules.vtkCommonCore import vtkIndent
    from schemaxis.pipeline import digest
    args = {'node': node, 'port': port, 'geometry': geometry, 'document': active.master.document}
    master = active.master
    self = Worker()
    proxy = active.handles[args['node']]
    proxy = active.backend.output_port(proxy, args['port'])
    info = proxy.GetDataInformation()
    assemblies = {}
    for name, assembly in (('Hierarchy', info.GetHierarchy()), ('Assembly', info.GetDataAssembly())):
        blocks = []
        if assembly is not None:
            root = ET.fromstring(assembly.SerializeToXML(vtkIndent()))

            def visit(element, depth=0, parent=None):
                identity = int(element.attrib['id'])
                path = assembly.GetNodePath(identity)
                blocks.append({'selector': path, 'label': element.get('label', element.tag),
                               'depth': depth, 'parent': parent})
                if len(blocks) > 10000:
                    fault('INSPECTION_LIMIT', 'Block hierarchy exceeds 10,000 entries')
                for child in element:
                    if child.tag != 'dataset':
                        visit(child, depth + 1, path)
            visit(root)
        assemblies[name] = blocks
    geometry = geometry_unavailable = None
    if args.get('geometry'):
        self.revision += 1
        self.active, self.prepared = active, (master, active.selection, None, [args['node']])
        try:
            objects = [item for item in self.geometry(port=port, skip_unsupported=True) if item['faces'] or item['edges']]
            if not objects:
                code = 'EMPTY_GEOMETRY' if not info.GetNumberOfCells() else 'UNSUPPORTED_GEOMETRY'
                fault(code, 'This result has no displayable faces or edges', node=node,
                      nativeType=info.GetDataClassName())
            geometry = {'objects': objects, 'units': 'native', 'revision': self.revision,
                        'faceIds': 'revision-scoped', 'documentDigest': digest(args['document']),
                        'observations': dict(active.observations)}
        except SchemaxisError as error:
            if error.fault.code not in ('LIVE_LIMIT', 'EMPTY_GEOMETRY', 'UNSUPPORTED_GEOMETRY'):
                raise
            geometry_unavailable = {'code': error.fault.code, 'message': error.fault.message}
        finally: self.active = self.prepared = None
    names = {}
    source = active.handles[node]
    properties = source.ListProperties()
    for native, key in (('MeshRegions','regions'), ('CellArrays','cellArrays')):
        if native in properties:
            names[key] = list(getattr(source, native).Available)
    if 'TimestepValues' in properties: names['availableTimes'] = list(source.TimestepValues)
    # Dataset metadata only: no Fetch or transfer of array tuples to Studio.
    fields = {}
    for association, arrays in (('POINTS', proxy.PointData), ('CELLS', proxy.CellData)):
        fields[association] = {}
        for key in arrays.keys():
            array = arrays[key]
            numeric = array.GetDataType() != 13
            def finite_range(component):
                values = list(array.GetRange(component)) if numeric else None
                return values if values is not None and all(math.isfinite(value) for value in values) else None
            components = array.GetNumberOfComponents()
            fields[association][key] = {'components': components, 'range': finite_range(-1),
                                       'componentRanges': [finite_range(i) for i in range(components)],
                                       'numeric': numeric}
    return inspection_reply({**names, 'geometry': geometry, 'node': args['node'], 'port': args['port'],
            **({'geometryUnavailable': geometry_unavailable} if geometry_unavailable else {}),
            'observation': {'bounds': list(info.GetBounds()), 'points': info.GetNumberOfPoints(), 'cells': info.GetNumberOfCells(),
                            'dataType': info.GetDataClassName(), 'fields': fields},
            'assemblies': assemblies, 'scope': 'Current draft input and its upstream dependencies; no publications'})


# Retain the adaptor-level import for existing native callers.
from schemaxis.live_transport import inspection_reply
