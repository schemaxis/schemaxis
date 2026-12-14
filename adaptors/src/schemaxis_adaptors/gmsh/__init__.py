# Copyright (C) 2026 David L. F. Gaden.
"""Gmsh, the part reference workflow R2 uses: one STEP solid meshed with tetrahedra.

    {"version": "schemaxis.gmsh/1", "units": "mm",
     "nodes": [{"id": "solid", "filter": "readSTEP", "options": {"file": {"$artifact": "cad", "name": "step"}}},
               {"id": "mesh", "filter": "tetrahedral", "inputs": {"input": "solid"}, "options": {"size": 2.5}}],
     "output": "mesh"}

The application here is a Python that has the `gmsh` module.
"""
import importlib.util
import json
from pathlib import Path
import sys

from schemaxis_core import Fault

from .. import Application, filters, keys, node_operations, nodes, solid_pipeline

SOLID = {'meaning': 'solid', 'encoding': 'step'}
MESH = {'meaning': 'mesh', 'encoding': 'vtu'}
VOCABULARY = json.loads(Path(__file__).with_name('operations.json').read_text(encoding='utf-8'))
FILTERS = filters(VOCABULARY)


class Gmsh(Application):
    version = 'schemaxis.gmsh/1'
    supported = ('4.15.2',)
    variable, programs = 'SCHEMAXIS_GMSH', ('python with the gmsh module',)

    def skeleton(self):
        return solid_pipeline('Gmsh', VOCABULARY)

    def operations(self):
        return node_operations('gmsh', VOCABULARY)

    def defaults(self):
        """The active environment can supply Gmsh without a configured interpreter."""
        return (sys.executable,) if importlib.util.find_spec('gmsh') else ()

    def check(self, document, location):
        keys(document, location, {'units', 'nodes', 'output'})
        if document.get('units', 'mm') != 'mm':
            raise Fault('UNSUPPORTED_UNITS', 'this vocabulary is in millimetres', location + '/units')
        found = list(nodes(document, location, FILTERS).values())
        if [node['filter'] for node in found] != ['readSTEP', 'tetrahedral'] or document.get('output') != found[1]['id']:
            raise Fault('INVALID_DOCUMENT', 'a document reads one STEP file, meshes it and hands the mesh on',
                        location + '/nodes')

    def outputs(self, document, location):
        return {'msh': {'path': 'result.msh', 'type': {'meaning': 'mesh', 'encoding': 'msh'}},
                'volume': {'path': 'volume.vtu', 'type': MESH}, 'boundary': {'path': 'boundary.vtu', 'type': MESH}}

    def accepts(self, document, location):
        return [(f'{location}/nodes/0/options/file', document['nodes'][0]['options']['file'], SOLID)]
