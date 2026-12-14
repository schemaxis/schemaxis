# Copyright (C) 2026 David L. F. Gaden.
"""Layers 2 and 3: scene/export vocabulary and native alone/together acceptance (design 7)."""
import csv
import json
import math
import pathlib
import shutil
import struct
import tempfile
import unittest

from acceptance import alone_against_together
from test_paraview import missing, workflow
from schemaxis_core import check, run
from schemaxis_adaptors.paraview import EXPORT_VOCABULARY, SCENE_VOCABULARY, ParaView


class Declarations(unittest.TestCase):
    def test_meanings_and_output_types(self):
        for option in SCENE_VOCABULARY.values():
            self.assertTrue(option['meaning'].endswith('.') and option['sets'] and option['search'])
        for encoding, export in EXPORT_VOCABULARY.items():
            self.assertTrue(export['meaning'].endswith('.') and export['search'])
            self.assertEqual(export['output'], {'meaning': 'table' if encoding == 'csv' else 'mesh',
                                                'encoding': encoding})
        association = EXPORT_VOCABULARY['csv']['options']['association']
        self.assertEqual(association['choices'], ['POINTS', 'CELLS'])
        self.assertEqual(association['default'], 'POINTS')
        document = workflow({'id': 'data', 'filter': 'wavelet'}, scenes=[{'id': 'image', 'geometry': ['data']}])['stages'][0]['document']
        document['exports'] = [{'id': encoding, 'input': 'data', 'format': encoding} for encoding in EXPORT_VOCABULARY]
        outputs = ParaView().outputs(document, '')
        self.assertEqual(outputs['image']['type'], {'meaning': 'image', 'encoding': 'png'})
        for encoding, export in EXPORT_VOCABULARY.items():
            self.assertEqual(outputs[encoding]['type'], export['output'])

    def test_invalid_options_and_documents(self):
        scene = {'id': 'image', 'geometry': ['data'], 'colour': ['POINTS', 'RTData']}
        cases = [(name, value, 'INVALID_OPTION', '/scenes/0/' + name) for name, value in
                 [('colour', 3), ('camera', {}), ('representation', 'solid'), ('colourMap', 'unknown'),
                  ('colourRange', [0]), ('legend', 1), ('parallel', 1), ('size', [0, 30])]]
        for name, value, code, location in cases:
            with self.subTest(option=name):
                problems = check(workflow({'id': 'data', 'filter': 'wavelet'}, scenes=[{**scene, name: value}]), readiness=False)
                self.assertEqual([(p['code'], p['location']) for p in problems], [(code, '/stages/0/document' + location)])
        for option in ('colourMap', 'colourRange', 'legend'):
            bad = {key: value for key, value in scene.items() if key != 'colour'}
            bad[option] = {'colourMap': 'Grayscale', 'colourRange': [0, 1], 'legend': True}[option]
            problems = check(workflow({'id': 'data', 'filter': 'wavelet'}, scenes=[bad]), readiness=False)
            self.assertEqual([(p['code'], p['location']) for p in problems], [('INVALID_SCENE', '/stages/0/document/scenes/0/colour')])
        for invalid in [None, {'id': 'image', 'geometry': ['absent']}, {'id': '../image', 'geometry': ['data']}]:
            problems = check(workflow({'id': 'data', 'filter': 'wavelet'}, scenes=[invalid]), readiness=False)
            self.assertEqual([(p['code'], p['location']) for p in problems], [('INVALID_SCENE', '/stages/0/document/scenes/0')])
        for export, suffix, code in [({'id': 'out', 'input': 'missing', 'format': 'csv'}, '', 'INVALID_EXPORT'),
                                     ({'id': 'out', 'input': 'data', 'format': 'bad'}, '/format', 'INVALID_EXPORT'),
                                     ({'id': 'out', 'input': 'data', 'format': 'vti', 'association': 'POINTS'}, '/association', 'INVALID_EXPORT'),
                                     ({'id': 'out', 'input': 'data', 'format': 'csv', 'association': 'BAD'}, '/association', 'INVALID_OPTION')]:
            template = workflow({'id': 'data', 'filter': 'wavelet'})
            template['stages'][0]['document']['exports'] = [export]
            problems = check(template, readiness=False)
            self.assertEqual([(p['code'], p['location']) for p in problems], [(code, '/stages/0/document/exports/0' + suffix)])


def fixtures(folder):
    """Tiny native grid fixtures with one cell and a cell scalar."""
    points = '<Points><DataArray type="Float32" NumberOfComponents="3" format="ascii">0 0 0 1 0 0 0 1 0 1 1 0 0 0 1 1 0 1 0 1 1 1 1 1</DataArray></Points>'
    cell = '<CellData Scalars="value"><DataArray type="Float32" Name="value" format="ascii">7</DataArray></CellData>'
    bodies = {
        'vts': ('StructuredGrid', '<StructuredGrid WholeExtent="0 1 0 1 0 1"><Piece Extent="0 1 0 1 0 1">' + cell + points + '</Piece></StructuredGrid>'),
        'vtu': ('UnstructuredGrid', '<UnstructuredGrid><Piece NumberOfPoints="8" NumberOfCells="1">' + cell + points + '<Cells><DataArray type="Int32" Name="connectivity" format="ascii">0 1 2 3 4 5 6 7</DataArray><DataArray type="Int32" Name="offsets" format="ascii">8</DataArray><DataArray type="UInt8" Name="types" format="ascii">11</DataArray></Cells></Piece></UnstructuredGrid>')}
    nodes = []
    for extension, (kind, body) in bodies.items():
        path = folder / ('input.' + extension)
        path.write_text('<VTKFile type="' + kind + '" version="0.1" byte_order="LittleEndian">' + body + '</VTKFile>')
        nodes.append({'id': extension, 'filter': {'vts': 'readStructuredGrid', 'vtu': 'readUnstructuredGrid'}[extension], 'options': {'files': [str(path)]}})
    return nodes


@unittest.skipIf(missing(), missing())
class Native(unittest.TestCase):
    def test_slice_image_corners_and_focal_plane_fallback(self):
        data = {'id': 'data', 'filter': 'wavelet'}
        cut = {'id': 'cut', 'filter': 'slice', 'inputs': {'input': 'data'},
               'options': {'origin': [0, {'$expr': 'position'}, 0], 'normal': [0, 2, 0]}}
        crinkle = {**cut, 'id': 'cells', 'options': {**cut['options'], 'crinkle': True}}
        scene = {'geometry': ['cut'], 'camera': {'direction': [1, 1, -0.5], 'up': [0, 0, 1]},
                 'size': [180, 120]}
        parallel = {**scene, 'id': 'parallel', 'parallel': True}
        perspective = {**scene, 'id': 'perspective', 'parallel': False}
        scenes = [parallel, perspective, {**parallel, 'id': 'mixed', 'geometry': ['cut', 'data']},
                  {**parallel, 'id': 'crinkle', 'geometry': ['cells']},
                  {**parallel, 'id': 'edge_on', 'camera': {**scene['camera'], 'direction': [1, 0, 0]}},
                  {**perspective, 'id': 'horizon', 'camera': {**scene['camera'], 'direction': [1, 0.1, 0]}}]
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            record = run(workflow(data, cut, crinkle, scenes=scenes, settings={'position': 0.6}), folder=root)
            self.assertEqual(record['status'], 'complete')
            self.assertEqual((record['summary']['run'], record['summary']['starts']), (1, 1))
            for entry in scenes:
                name = entry['id']
                with self.subTest(scene=name):
                    image = root / record['states'][0]['view'][name]
                    png = image.read_bytes()
                    self.assertEqual(png[:8], b'\x89PNG\r\n\x1a\n')
                    self.assertEqual(struct.unpack('>II', png[16:24]), (180, 120))
                    metadata = json.loads(image.with_suffix('.png.metadata.json').read_text())
                    spatial = metadata['spatial']
                    self.assertEqual(spatial['frame'], 'native-world')
                    self.assertEqual(spatial['cornerOrder'], ['top-left', 'top-right', 'bottom-right', 'bottom-left'])
                    self.assertEqual((spatial['pixelOrigin'], spatial['rowDirection']), ('top-left', 'down'))
                    camera = spatial['camera']
                    self.assertEqual(camera['parallel'], entry['parallel'])
                    if name in ('parallel', 'perspective'):
                        self.assertEqual(spatial['mapping'], 'pixel-edge-rays-to-slice-plane')
                        self.assertEqual(spatial['plane'], {'origin': [0, 0.6, 0], 'normal': [0, 1, 0]})
                        self.check_slice_screen_edges(spatial)
                    else:
                        self.assertEqual(spatial['mapping'], 'camera-focal-plane')
                        self.assertEqual(spatial['plane']['origin'], camera['focalPoint'])

    def check_slice_screen_edges(self, spatial):
        """Forward-project the intersections into the explicit camera basis of the fixture."""
        camera = spatial['camera']
        for corner, (x, y) in zip(spatial['corners'], ((-1, 1), (1, 1), (1, -1), (-1, -1)), strict=True):
            self.assertAlmostEqual(corner[1], 0.6, places=9)
            centre = camera['focalPoint'] if camera['parallel'] else camera['position']
            dx, dy, dz = (a - b for a, b in zip(corner, centre))
            height = camera['scale']
            if not camera['parallel']:
                depth = (2 * dx + 2 * dy - dz) / 3
                self.assertGreater(depth, 0)
                height = depth * math.tan(math.radians(camera['viewAngle']) / 2)
            self.assertAlmostEqual((dx - dy) / (math.sqrt(2) * height * 1.5), x, places=9)
            self.assertAlmostEqual((dx + dy + 4 * dz) / (math.sqrt(18) * height), y, places=9)

    def test_scene_option_sweep_and_every_export(self):
        folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        nodes = [{'id': 'data', 'filter': 'wavelet'},
                 {'id': 'cut', 'filter': 'slice', 'inputs': {'input': 'data'}, 'options': {'origin': [0, 0, 0], 'normal': [0, 0, 1]}}] + fixtures(folder)
        scenes = []
        for index, (representation, palette) in enumerate(zip(SCENE_VOCABULARY['representation']['choices'], SCENE_VOCABULARY['colourMap']['choices'])):
            scenes.append({'id': 'style' + str(index), 'geometry': ['cut'], 'colour': ['POINTS', 'RTData'],
                           'representation': representation, 'colourMap': palette,
                           'colourRange': {'$expr': 'scale'}, 'legend': {'$expr': 'legend'},
                           'parallel': {'$expr': 'parallel'}, 'size': {'$expr': 'pixels'},
                           'camera': {'direction': {'$expr': 'direction'}, 'up': [0, 1, 0]}})
        scenes += [{'id': 'legacy', 'geometry': ['vtu'], 'colour': 'value'},
                   {'id': 'cell', 'geometry': ['vtu'], 'colour': ['CELLS', 'value']},
                   {'id': 'plain', 'geometry': ['vtu']},
                   {'id': 'mixed', 'geometry': ['vtu', 'cut', 'data', 'cut'], 'colour': ['POINTS', 'RTData'],
                    'legend': True, 'size': [160, 120]}]
        baseline = {'id': 'baseline', 'geometry': ['data'], 'colour': ['POINTS', 'RTData'],
                    'representation': 'Surface', 'colourMap': 'Cool to Warm', 'colourRange': [0, 280],
                    'legend': False, 'parallel': False, 'size': [160, 120],
                    'camera': {'direction': [1, 1, -1], 'up': [0, 1, 0]}}
        scenes.append(baseline)
        for name, value in [('representation', 'Surface With Edges'), ('colourMap', 'Grayscale'), ('viridis', 'Viridis (matplotlib)'), ('wire', 'Wireframe'),
                            ('colourRange', [100, 200]), ('legend', True), ('parallel', True),
                            ('camera', {'direction': [0, 0, -1], 'up': [0, 1, 0]})]:
            scenes.append({**baseline, 'id': 'effect_' + name, {'viridis': 'colourMap', 'wire': 'representation'}.get(name, name): value})
        template = workflow(*nodes, scenes=scenes, settings={'scale': [0, 100], 'legend': False, 'parallel': False,
                                                           'pixels': [160, 120], 'direction': [0, 0, -1]})
        template['stages'][0]['document']['exports'] = [{'id': extension, 'input': source, 'format': extension}
            for extension, source in [('csv', 'cut'), ('vtp', 'cut'), ('vti', 'data'), ('vtu', 'vtu'), ('vts', 'vts')]]
        template['stages'][0]['document']['exports'].append(
            {'id': 'cell_table', 'input': 'vtu', 'format': 'csv', 'association': 'CELLS'})
        parameters = {'version': 'schemaxis.parameters/1', 'settings': {
            name: {'$analytic': {'type': 'values', 'values': pair, 'sync': 'style'}}
            for name, pair in [('scale', [[0, 100], [100, 280]]), ('legend', [False, True]),
                               ('parallel', [False, True]), ('pixels', [[160, 120], [200, 140]]),
                               ('direction', [[0, 0, -1], [1, 1, -1]])]}}
        together, alone = alone_against_together(self, template, parameters, folder)
        self.assertEqual((together['summary']['run'], together['summary']['starts'], alone), (2, 1, 2))
        output = folder / 'together' / 'outputs' / 'view'
        for index in range(3):
            pictures = sorted(output.glob('style' + str(index) + '*.png'))
            self.assertEqual(len(pictures), 2)
            self.assertNotEqual(pictures[0].read_bytes(), pictures[1].read_bytes())
            for picture in pictures:
                metadata = json.loads(pathlib.Path(str(picture) + '.metadata.json').read_text())
                parallel = '__parallel_true' in picture.name
                self.assertEqual(metadata['spatial']['camera']['parallel'], parallel)
                self.assertEqual(metadata['colour'], {'association': 'POINTS', 'name': 'RTData',
                    'range': [100, 280] if parallel else [0, 100], 'legend': parallel, 'nodes': ['cut']})
            self.assertEqual({struct.unpack('>II', p.read_bytes()[16:24]) for p in pictures}, {(160, 120), (200, 140)})
        self.assertEqual(next(output.glob('legacy*.png')).read_bytes(), next(output.glob('cell*.png')).read_bytes())
        self.assertNotEqual(next(output.glob('plain*.png')).read_bytes(), next(output.glob('cell*.png')).read_bytes())
        for companion in output.glob('plain*.png.metadata.json'):
            self.assertNotIn('colour', json.loads(companion.read_text()))
        for companion in output.glob('cell*.png.metadata.json'):
            colour = json.loads(companion.read_text())['colour']
            self.assertEqual((colour['association'], colour['name'], colour['nodes']), ('CELLS', 'value', ['vtu']))
            self.assertTrue(all(math.isfinite(endpoint) for endpoint in colour['range']))
            self.assertLessEqual(colour['range'][0], 7)
            self.assertGreaterEqual(colour['range'][1], 7)
        for companion in output.glob('mixed*.png.metadata.json'):
            colour = json.loads(companion.read_text())['colour']
            self.assertEqual((colour['association'], colour['name'], colour['legend'], colour['nodes']),
                             ('POINTS', 'RTData', True, ['cut', 'data']))
            self.assertAlmostEqual(colour['range'][0], 37.3531, places=3)
            self.assertAlmostEqual(colour['range'][1], 276.8288, places=3)
        baseline_bytes = next(output.glob('baseline*.png')).read_bytes()
        for name in ('representation', 'colourMap', 'viridis', 'wire', 'colourRange', 'legend', 'parallel', 'camera'):
            self.assertNotEqual(next(output.glob('effect_' + name + '*.png')).read_bytes(), baseline_bytes, name)
        for extension, kind in [('vtp', 'PolyData'), ('vtu', 'UnstructuredGrid'), ('vti', 'ImageData'), ('vts', 'StructuredGrid')]:
            paths = list(output.glob('*.' + extension))
            self.assertTrue(paths)
            for path in paths:
                header = path.read_bytes().split(b'<AppendedData')[0]
                self.assertIn(('type="' + kind + '"').encode(), header)
        for path in output.glob('csv*.csv'):
            self.assertIn('RTData', path.read_text())
        for path in output.glob('cell_table*.csv'):
            with path.open() as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([float(row['value']) for row in rows], [7.0])
        print('scenes: ParaView native, 2 states, together 1 start, alone 2 starts; all five export formats')


if __name__ == '__main__':
    unittest.main()
