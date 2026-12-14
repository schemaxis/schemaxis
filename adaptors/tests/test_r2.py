# Copyright (C) 2026 David L. F. Gaden.
"""Reference workflow R2: FreeCAD -> Gmsh -> ParaView, box height 5, 7, 5 mm.

The applications are found as design 5.4 says; on a machine where they are not on the
search path, set SCHEMAXIS_FREECAD, SCHEMAXIS_GMSH and SCHEMAXIS_PARAVIEW.
"""
import copy
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from schemaxis_core import Fault, check, compare, plan, register, run
from schemaxis_adaptors.freecad import FreeCAD
from schemaxis_adaptors.gmsh import Gmsh
from schemaxis_adaptors.paraview import ParaView

R2 = pathlib.Path(__file__).resolve().parents[1] / 'reference' / 'r2'
ADAPTORS = [FreeCAD(), Gmsh(), ParaView()]
for adaptor in ADAPTORS:
    register(adaptor)


def load(name):
    with open(R2 / name, encoding='utf-8') as handle:
        return json.load(handle)


def missing():
    for adaptor in ADAPTORS:
        try:
            adaptor.locate()
        except Fault as fault:
            return fault.message


class Inspection(unittest.TestCase):
    """Layer 3: the three documents are checked without starting an application."""

    def codes(self, change):
        template = load('template.json')
        change(template['stages'])
        return [problem['code'] for problem in check(template, load('parameters.json'), readiness=False)]

    def test_nothing_is_started(self):
        with mock.patch.object(subprocess, 'Popen', side_effect=AssertionError('a process was started')):
            self.assertEqual(self.codes(lambda stages: None), [])
            checked = plan(load('template.json'), load('parameters.json'))
        self.assertEqual((checked.states, len(checked.jobs)), (3, 6))

    def test_faults(self):
        def wrong_type(stages):
            stages[2]['document']['nodes'][0]['options']['files'][0]['name'] = 'msh'

        def unknown_filter(stages):
            stages[0]['document']['nodes'][0]['filter'] = 'sphere'

        def negative(stages):
            stages[1]['document']['nodes'][1]['options']['size'] = -1

        def unknown_node(stages):
            stages[2]['document']['scenes'][0]['geometry'] = ['nowhere']

        for code, change in (('TYPE_MISMATCH', wrong_type), ('UNKNOWN_FILTER', unknown_filter),
                             ('INVALID_OPTION', negative), ('INVALID_SCENE', unknown_node)):
            with self.subTest(code):
                self.assertEqual(self.codes(change), [code])


@unittest.skipIf(missing(), missing())
class ReferenceWorkflow2(unittest.TestCase):
    def setUp(self):
        self.folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def test_same_results_as_every_state_run_on_its_own_with_fewer_starts(self):
        template, values = load('template.json'), load('parameters.json')
        template['stages'][0]['document']['nodes'].append(
            {'id': 'unused', 'filter': 'box', 'options': {'length': 2, 'width': 3, 'height': 4}})
        together = run(template, values, self.folder / 'together')
        alone = 0
        for state, height in enumerate([5, 7, 5]):
            single = copy.deepcopy(values)
            single['dimensions']['height'] = height
            single = run(template, single, self.folder / f'alone{state}')
            alone += single['summary']['starts']
            self.assertEqual(compare(together, single, [(state, 0)]), [])
            self.check_geometry(self.folder / f'alone{state}', height, '', {})
        for height in (5, 7):
            self.check_geometry(self.folder / 'together', height, f'__height_{height}', {'height': height})
        self.assertEqual(together['summary'], {**together['summary'], 'states': 3, 'jobs': 6, 'run': 6, 'starts': 3})
        self.assertEqual([warning for warning in together['summary']['warnings'] if 'swap' not in warning], [])
        self.assertEqual(alone, 9)
        self.assertEqual(together['states'][0], together['states'][2])
        outputs = self.folder / 'together' / 'outputs'
        self.assertEqual(sorted(path.name for path in (outputs / 'inspect').iterdir()), [
            'integral__height_5.csv', 'integral__height_7.csv', 'picture__height_5.png',
            'picture__height_5.png.metadata.json', 'picture__height_7.png', 'picture__height_7.png.metadata.json'])
        table = (outputs / 'inspect' / 'integral__height_7.csv').read_text().splitlines()
        self.assertEqual(dict(zip(json.loads(f'[{table[0]}]'), table[1].split(',')))['Volume'], '1400')
        picture = outputs / 'inspect' / 'picture__height_7.png'
        known = json.loads((outputs / 'inspect' / 'picture__height_7.png.metadata.json').read_text())
        self.assertEqual((known['artifact']['file'], known['properties'], len(known['spatial']['corners'])),
                         ('picture__height_7.png', {'height': 7}, 4))
        self.assertEqual(known['artifact']['sha256'], hashlib.sha256(picture.read_bytes()).hexdigest())

    def companion(self, path, kind, properties):
        """Check a published companion against the actual sibling it describes."""
        known = json.loads(path.with_name(path.name + '.metadata.json').read_text())
        self.assertEqual(known['version'], 'schemaxis.artifact-metadata/1')
        self.assertEqual(known['artifact'], {
            'file': path.name, 'kind': kind, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
        self.assertEqual(known['size']['bytes'], path.stat().st_size)
        self.assertEqual(known['properties'], properties)
        self.assertEqual(known['spatial']['state'], 'known')
        self.assertEqual(known['spatial']['units'], 'mm')
        self.assertEqual(known['spatial']['boundsOrder'], ['xmin', 'xmax', 'ymin', 'ymax', 'zmin', 'zmax'])
        return known

    def check_step(self, path, metadata, expected):
        """Measure the exported box from the STEP solid, length unit and vertices."""
        text = path.read_text(encoding='ascii')
        self.assertRegex(text, r'LENGTH_UNIT\(\)\s+NAMED_UNIT\(\*\)\s+SI_UNIT\(\.MILLI\.,\s*\.METRE\.\)')
        solids = re.findall(r'^#\d+\s*=\s*MANIFOLD_SOLID_BREP\(', text, re.MULTILINE)
        self.assertEqual(len(solids), 1)
        self.assertEqual(metadata['size']['solids'], len(solids))
        points = dict(re.findall(r"^(#\d+)\s*=\s*CARTESIAN_POINT\('',\s*\(([^)]+)\)\);", text, re.MULTILINE))
        vertex_ids = re.findall(r"^#\d+\s*=\s*VERTEX_POINT\('',\s*(#\d+)\);", text, re.MULTILINE)
        self.assertEqual(len(vertex_ids), 8)
        vertices = [tuple(float(value) for value in points[tag].split(',')) for tag in vertex_ids]
        bounds = [value for axis in zip(*vertices, strict=True) for value in (min(axis), max(axis))]
        self.assertEqual(bounds, expected)
        for actual, measured in zip(metadata['spatial']['bounds'], bounds, strict=True):
            self.assertAlmostEqual(actual, measured)

    def check_geometry(self, run_folder, height, suffix, properties):
        """Check companions against the selected box and both serialized VTUs."""
        outputs = run_folder / 'outputs'
        expected = [0, 20, 0, 10, 0, height]
        step = outputs / 'cad' / f'model{suffix}.step'
        self.check_step(step, self.companion(step, 'solid', properties), expected)

        for stem, width, cell_type in (('volume', 4, 10), ('boundary', 3, 5)):
            path = outputs / 'mesh' / f'{stem}{suffix}.vtu'
            mesh = self.companion(path, 'mesh', properties)
            piece = ET.parse(path).find('UnstructuredGrid/Piece')
            coordinates = [float(value) for value in piece.findtext('Points/DataArray').split()]
            points = list(zip(coordinates[::3], coordinates[1::3], coordinates[2::3], strict=True))
            arrays = {array.get('Name'): [int(value) for value in array.text.split()]
                      for array in piece.findall('Cells/DataArray')}
            used = set(arrays['connectivity'])
            cells = len(arrays['offsets'])
            self.assertTrue(used)
            self.assertGreater(cells, 0)
            self.assertEqual(used, set(range(len(points))))
            self.assertEqual(arrays['offsets'], list(range(width, len(arrays['connectivity']) + 1, width)))
            self.assertEqual(arrays['offsets'][-1], len(arrays['connectivity']))
            self.assertEqual(arrays['types'], [cell_type] * cells)
            self.assertEqual((mesh['size']['points'], mesh['size']['cells']), (len(used), cells))
            self.assertEqual((int(piece.get('NumberOfPoints')), int(piece.get('NumberOfCells'))), (len(used), cells))
            axes = zip(*(points[index] for index in used))
            bounds = [value for axis in axes for value in (min(axis), max(axis))]
            self.assertEqual(mesh['spatial']['bounds'], bounds)
            for actual, measure in zip(bounds, expected, strict=True):
                self.assertAlmostEqual(actual, measure)

    def test_a_step_file_varies_only_as_its_adaptor_says(self):
        """FreeCAD's declared variation on guarantee 1: the time of writing in the header."""
        template = load('template.json')
        template['stages'] = template['stages'][:1]
        first = run(template, None, self.folder / 'first')
        time.sleep(1.1)
        second = run(template, None, self.folder / 'second')
        files = [(self.folder / name / 'outputs' / 'cad' / 'model.step').read_bytes() for name in ('first', 'second')]
        self.assertNotEqual(files[0], files[1])
        self.assertEqual(compare(first, second), [])
        self.assertIn('time it was written', FreeCAD.variations[0])


if __name__ == '__main__':
    unittest.main()
