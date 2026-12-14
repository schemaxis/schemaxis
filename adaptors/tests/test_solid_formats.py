# Copyright (C) 2026 David L. F. Gaden.
"""FreeCAD format selection through inspection and native execution."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from schemaxis_core import Fault, check, compare, plan, register, run, schema
from schemaxis_adaptors.freecad import FreeCAD

R2 = Path(__file__).resolve().parents[1] / 'reference' / 'r2'
CAD = FreeCAD()
register(CAD)


def geometry():
    """The CAD half of R2, with its independent repeated-height parameters."""
    template = json.loads((R2 / 'template.json').read_text())
    template['stages'] = template['stages'][:1]
    return template, json.loads((R2 / 'parameters.json').read_text())


class FormatInspection(unittest.TestCase):
    def test_formats_are_optional_ordered_and_declared(self):
        template, _ = geometry()
        document = template['stages'][0]['document']
        self.assertEqual(plan(template).stages[0].outputs, {
            'step': {'path': 'model.step', 'type': {'meaning': 'solid', 'encoding': 'step'}}})

        names = ['brep', 'step']
        selected = CAD.with_outputs(document, names)
        names.clear()
        template['stages'][0]['document'] = selected
        outputs = plan(template).stages[0].outputs
        self.assertEqual(list(outputs), ['brep', 'step'])
        self.assertEqual(outputs['brep'], {'path': 'model.brep', 'type': {'meaning': 'solid', 'encoding': 'brep'}})
        self.assertEqual(CAD.representations(document, 'step'), {'brep': outputs['brep']['type']})
        self.assertEqual(CAD.representations(selected, 'brep'), {'step': outputs['step']['type']})
        self.assertEqual(CAD.representations(document, 'other'), {})
        self.assertNotIn('formats', document)

        shape = schema(CAD.version)
        self.assertNotIn('formats', shape['required'])
        formats = shape['properties']['formats']['anyOf'][0]
        self.assertEqual(formats['items']['enum'], ['step', 'brep'])
        self.assertTrue(formats['uniqueItems'])
        formats['default'].append('brep')
        self.assertEqual(CAD.skeleton()['properties']['formats']['default'], ['step'])

    def test_invalid_formats_are_rejected_before_launch(self):
        template, values = geometry()
        document = template['stages'][0]['document']
        with mock.patch.object(subprocess, 'Popen', side_effect=AssertionError('a process was started')):
            for formats in (None, 'step', [], ['step', 'step'], ['stl'], [{}], [{'$expr': 'height'}]):
                with self.subTest(formats=formats):
                    document['formats'] = formats
                    problems = check(template, values)
                    self.assertEqual([(fault['code'], fault['location']) for fault in problems],
                                     [('INVALID_DOCUMENT', '/stages/0/document/formats')])

    def test_only_step_ignores_the_file_header_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = (Path(directory) / name for name in ('first', 'second'))
            first.write_bytes(b"FILE_NAME('model.step','2018-01-01T00:00:00');\n")
            second.write_bytes(b"FILE_NAME('model.step','2018-01-02T00:00:00');\n")
            self.assertTrue(CAD.same('step', first, second))
            self.assertTrue(CAD.same('brep', first, first))
            self.assertFalse(CAD.same('brep', first, second))


class NativeFormats(unittest.TestCase):
    def setUp(self):
        try:
            self.program = CAD.locate()['program']
        except Fault as fault:
            self.skipTest(fault.message)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def read_solids(self, paths):
        """Reopen each native artifact in a separate FreeCAD process and measure it."""
        script = self.folder / 'read_solids.py'
        script.write_text('''import json
import os
import Part

measurements = []
for path in json.loads(os.environ['SCHEMAXIS_TEST_SOLIDS']):
    shape = Part.read(path)
    box = shape.BoundBox
    bounds = [box.XMin, box.XMax, box.YMin, box.YMax, box.ZMin, box.ZMax]
    measurements.append([shape.isValid(), len(shape.Solids), bounds, shape.Volume])
print('SCHEMAXIS_SOLIDS ' + json.dumps(measurements), flush=True)
''')
        result = subprocess.run([self.program, str(script)], cwd=self.folder, text=True,
                                capture_output=True, timeout=15, check=True,
                                env={**os.environ, 'SCHEMAXIS_TEST_SOLIDS': json.dumps([str(path) for path in paths])})
        marker = 'SCHEMAXIS_SOLIDS '
        measured = [line[len(marker):] for line in result.stdout.splitlines() if line.startswith(marker)]
        self.assertEqual(len(measured), 1, result.stdout + result.stderr)
        return json.loads(measured[0])

    def test_r2_heights_reopen_and_match_isolated_runs(self):
        template, values = geometry()
        document = template['stages'][0]['document']
        document['formats'] = ['brep', 'step']
        together = run(template, values, self.folder / 'together')
        summary = together['summary']
        self.assertEqual((summary['states'], summary['jobs'], summary['run'], summary['starts']), (3, 2, 2, 1))
        self.assertEqual(together['states'][0], together['states'][2])
        paths, heights = [], []
        for state, height in enumerate([5, 7]):
            values['dimensions']['height'] = height
            alone = run(template, values, self.folder / f'alone{height}')
            pairs = [(state, 0)] if state else [(0, 0), (2, 0)]
            self.assertEqual(compare(together, alone, pairs), [])
            for name in ('brep', 'step'):
                path = self.folder / 'together' / 'outputs' / 'cad' / f'model__height_{height}.{name}'
                companion = json.loads(path.with_name(path.name + '.metadata.json').read_text())
                self.assertEqual(companion['artifact']['kind'], 'solid')
                self.assertEqual(companion['properties'], {'height': height})
                self.assertEqual(companion['size'], {'bytes': path.stat().st_size, 'solids': 1})
                self.assertEqual(companion['spatial']['bounds'], [0, 20, 0, 10, 0, height])
                paths.append(path)
                heights.append(height)

        for (valid, solids, bounds, volume), height in zip(self.read_solids(paths), heights, strict=True):
            self.assertTrue(valid)
            self.assertEqual(solids, 1)
            self.assertEqual(bounds, [0, 20, 0, 10, 0, height])
            self.assertAlmostEqual(volume, 20 * 10 * height)

    def test_brep_only_and_default_write_only_the_selected_formats(self):
        template, _ = geometry()
        document = template['stages'][0]['document']
        for name in ('step', 'brep'):
            with self.subTest(name=name):
                if name == 'brep':
                    document['formats'] = ['brep']
                result = run(template, folder=self.folder / name)
                job, = result['jobs'].values()
                self.assertEqual(list(job['outputs']), [name])
                expected = [f'model.{name}', f'model.{name}.metadata.json']
                self.assertEqual(sorted(path.name for path in (self.folder / name / job['folder']).iterdir()), expected)
                published = self.folder / name / 'outputs' / 'cad'
                self.assertEqual(sorted(path.name for path in published.iterdir()), expected)
