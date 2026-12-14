# Copyright (C) 2026 David L. F. Gaden.
"""Runs inside a Python with Gmsh (layer 2): one job's document becomes its mesh files."""
import json
import math
import os
from pathlib import Path

import gmsh

VOCABULARY = json.loads(Path(__file__).with_name('operations.json').read_text(encoding='utf-8'))
SETTINGS = {'Mesh.MeshSizeFromPoints': 0, 'Mesh.MeshSizeFromCurvature': 0, 'Mesh.MeshSizeExtendFromBoundary': 0,
            'Mesh.Algorithm3D': 1, 'Mesh.Optimize': 1, 'Mesh.ElementOrder': 1, 'Mesh.MshFileVersion': 2.2,
            'Mesh.Binary': 0, 'Mesh.SaveAll': 0, 'General.NumThreads': 1, 'General.Terminal': 0}
TRIANGLE, TETRAHEDRON = (2, 3, 5), (4, 4, 10)     # Gmsh element type, nodes per cell, VTK cell type


def apply(document, folder, inputs):
    source, mesh = document['nodes']
    options = {name: spec['default'] for name, spec in VOCABULARY[mesh['filter']]['options'].items()
               if 'default' in spec}
    options.update(mesh['options'])
    if gmsh.isInitialized():
        gmsh.finalize()
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.model.add('Schemaxis')
        gmsh.option.setString('Geometry.OCCTargetUnit', 'MM')
        for name, value in {**SETTINGS, 'Mesh.MeshSizeMin': options['size'], 'Mesh.MeshSizeMax': options['size']}.items():
            gmsh.option.setNumber(name, value)
        solids = gmsh.model.occ.importShapes(source['options']['file'], highestDimOnly=True, format='step')
        gmsh.model.occ.synchronize()
        faces = sorted({abs(tag) for _, tag in gmsh.model.getBoundary(solids, oriented=False)})
        gmsh.model.addPhysicalGroup(3, [tag for _, tag in solids], tag=1, name=options['volumeName'])
        gmsh.model.addPhysicalGroup(2, faces, tag=2, name=options['boundaryName'])
        gmsh.model.mesh.generate(3)
        gmsh.write(os.path.join(folder, 'result.msh'))
        tags, coordinates, _ = gmsh.model.mesh.getNodes()
        points = {int(tag): [float(value) for value in coordinates[3 * index:3 * index + 3]]
                  for index, tag in enumerate(tags)}
        for name, (kind, width, cell) in (('volume.vtu', TETRAHEDRON), ('boundary.vtu', TRIANGLE)):
            corners = [int(tag) for tag in gmsh.model.mesh.getElementsByType(kind)[1]]
            write(os.path.join(folder, name), points, corners, width, cell)
    finally:
        gmsh.finalize()


def write(path, points, corners, width, cell):
    """Write one cell type as a text grid and measure only its referenced points."""
    used = {tag: index for index, tag in enumerate(sorted(set(corners)))}
    cells = len(corners) // width
    lower, upper = [math.inf] * 3, [-math.inf] * 3
    finite = True
    coordinates = []
    for tag in used:
        for axis, value in enumerate(points[tag]):
            coordinates.append(repr(value))
            if math.isfinite(value):
                lower[axis] = min(lower[axis], value)
                upper[axis] = max(upper[axis], value)
            else:
                finite = False

    def array(kind, name, values, components=1):
        return (f'<DataArray type="{kind}" Name="{name}" NumberOfComponents="{components}" format="ascii">\n'
                + ' '.join(values) + '\n</DataArray>\n')

    with open(path, 'w', encoding='ascii') as handle:
        handle.write('<?xml version="1.0"?>\n<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian">\n'
                     f'<UnstructuredGrid>\n<Piece NumberOfPoints="{len(used)}" NumberOfCells="{cells}">\n<Points>\n'
                     + array('Float64', 'Points', coordinates, 3)
                     + '</Points>\n<Cells>\n'
                     + array('Int64', 'connectivity', [str(used[tag]) for tag in corners])
                     + array('Int64', 'offsets', [str(width * (index + 1)) for index in range(cells)])
                     + array('UInt8', 'types', [str(cell)] * cells)
                     + '</Cells>\n</Piece>\n</UnstructuredGrid>\n</VTKFile>\n')
    spatial = {'state': 'unknown', 'units': 'mm'}
    if used and finite:
        spatial.update(state='known', bounds=[value for pair in zip(lower, upper) for value in pair],
                       boundsOrder=['xmin', 'xmax', 'ymin', 'ymax', 'zmin', 'zmax'])
    with open(path + '.metadata.json', 'w', encoding='utf-8') as handle:
        json.dump({'artifact': {'kind': 'mesh'},
                   'size': {'bytes': os.path.getsize(path), 'points': len(used), 'cells': cells},
                   'spatial': spatial}, handle, allow_nan=False)
