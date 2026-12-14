# Copyright (C) 2026 David L. F. Gaden.
"""Layer 3. Discovery, placement and checking share the adaptor declarations."""
import subprocess
import unittest
from unittest import mock

from schemaxis_core import Fault, operations, register
from schemaxis_adaptors.freecad import FreeCAD
from schemaxis_adaptors.gmsh import Gmsh
from schemaxis_adaptors.paraview import EXPORT_VOCABULARY, ParaView, SCENE_VOCABULARY, VOCABULARY


class Discovery(unittest.TestCase):
    def setUp(self):
        registry = mock.patch.dict('schemaxis_core.adaptors._registered', clear=True)
        registry.start()
        self.addCleanup(registry.stop)
        for application in FreeCAD, Gmsh, ParaView:
            register(application())

    def test_all_declarations_are_available_in_order(self):
        with mock.patch.object(subprocess, 'Popen', side_effect=AssertionError('an application started')):
            rows = operations(document_version=ParaView.version)
        expected = [*VOCABULARY.items(), *EXPORT_VOCABULARY.items(), *SCENE_VOCABULARY.items()]
        self.assertEqual([(row['name'], row['definition']) for row in rows], expected)
        group, = [row for row in rows if row['name'] == 'group']
        self.assertEqual(group['fragment']['inputs'], {'input': ['<upstream node ID>']})

    def test_search(self):
        for query, kind, name in [('cutting plane', 'filter', 'slice'), ('generated test data', 'source', 'wavelet'),
                                  ('csv', 'export', 'csv'), ('scalar bar', 'scene', 'legend'),
                                  ('Integrate Variables', 'filter', 'integrate'), ('crinkle', 'filter', 'slice')]:
            with self.subTest(query=query):
                row, = operations(query, kind=kind, adaptor='paraview')
                self.assertEqual(row['name'], name)
        for query in ('cut', 'plane cut'):
            self.assertTrue({'slice', 'clip'} <= {row['name'] for row in operations(query, adaptor='paraview')})
        self.assertEqual(operations('vtu', adaptor='paraview')[0]['name'], 'vtu')
        self.assertIn('reader', {row['kind'] for row in operations('vtu', adaptor='paraview')})
        self.assertEqual(operations('nonexistent term', adaptor='paraview'), [])

    def test_solid_and_mesh_fragments(self):
        box, = operations(adaptor='freecad')
        solid, mesh = operations(adaptor='gmsh')
        self.assertEqual([box['kind'], solid['kind'], mesh['kind']], ['source', 'reader', 'filter'])
        self.assertEqual(box['fragment']['options'], dict.fromkeys(('length', 'width', 'height'), '<number>'))
        self.assertEqual(solid['fragment']['options'], {'file': '<file>'})
        self.assertEqual(mesh['fragment']['options'], {'size': '<number>'})
        self.assertEqual(mesh['definition']['options']['volumeName']['default'], 'volume')
        for row, identity, value in ((box, 'body', 2), (solid, 'body', 'body.step'), (mesh, 'mesh', 1)):
            node = row['fragment']
            node['id'] = identity
            node['options'] = dict.fromkeys(node['options'], value)
        mesh['fragment']['inputs']['input'] = 'body'
        FreeCAD().check({'nodes': [box['fragment']], 'output': 'body'}, '')
        document = {'nodes': [solid['fragment'], mesh['fragment']], 'output': 'mesh'}
        Gmsh().check(document, '')
        mesh['fragment']['options'].clear()
        with self.assertRaises(Fault) as raised:
            Gmsh().check(document, '')
        self.assertEqual(raised.exception.observed['required'], ['size'])
