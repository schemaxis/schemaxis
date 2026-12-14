# Copyright (C) 2026 David L. F. Gaden.
"""Layer 3 declaration faults and layer 2 kept-open acceptance for generated sources
and field-free filters, serving design 5.3, 5.5 and 5.8."""
import copy
import csv
import itertools
import re
import pathlib
import shutil
import tempfile
import unittest

from acceptance import alone_against_together
from schemaxis_core import check
from schemaxis_adaptors.paraview import VOCABULARY
from test_paraview import missing, values, workflow


def node(identity, operation, source=None, **options):
    """A generated source or one-input filter for an acceptance workflow."""
    result = {'id': identity, 'filter': operation, 'options': options}
    if source:
        result['inputs'] = {'input': source}
    return result


# Each case varies an option of the operation under test, never its input.
CASES = {
    'wavelet': ('maximum', [100, 200], [], {}, 'POINTS'),
    'sphere': ('radius', [0.5, 1.0], [], {}, 'POINTS'),
    'line': ('resolution', [2, 5], [], {}, 'POINTS'),
    'cone': ('height', [1.0, 2.0], [], {}, 'POINTS'),
    'cylinder': ('height', [1.0, 2.0], [], {}, 'POINTS'),
    'plane': ('xResolution', [1, 3], [], {}, 'POINTS'),
    'disk': ('outerRadius', [0.5, 1.0], [], {}, 'POINTS'),
    'slice': ('origin', [[0, 0, 0], [3, 0, 0]], [node('source', 'wavelet')],
              {'normal': [1, 0, 0]}, 'POINTS'),
    'cellSize': ('volume', [False, True], [node('source', 'wavelet')], {}, 'CELLS'),
    'clip': ('origin', [[0, 0, 0], [3, 0, 0]], [node('source', 'wavelet')],
             {'normal': [1, 0, 0]}, 'POINTS'),
    'transform': ('translate', [[0, 0, 0], [2, 0, 0]], [node('source', 'sphere')], {}, 'POINTS'),
    'elevation': ('range', [[0, 1], [2, 4]], [node('source', 'sphere')], {}, 'POINTS'),
    'normals': ('featureAngle', [1, 180], [node('source', 'cone', resolution=12)],
                {'splitting': True}, 'POINTS'),
    'reflect': ('copyInput', [False, True], [node('source', 'sphere')], {'plane': 'X'}, 'POINTS'),
    'shrink': ('factor', [0.2, 0.8], [node('source', 'sphere')], {}, 'POINTS'),
    'integrate': ('divideByVolume', [False, True],
                  [node('raw', 'wavelet'), node('source', 'generateIds', 'raw')], {}, 'CELLS'),
    'curvature': ('type', ['Gaussian', 'Mean'], [node('source', 'sphere')], {}, 'POINTS'),
    'generateIds': ('pointIds', [False, True], [node('source', 'sphere')], {}, 'POINTS'),
}


def document(operation):
    """The same generated pipeline used for faults and two-state native acceptance."""
    option, given, upstream, fixed, association = CASES[operation]
    nodes = copy.deepcopy(upstream)
    nodes.append(node('tested', operation, 'source' if upstream else None,
                      **fixed, **{option: {'$expr': 'setting'}}))
    template = workflow(*nodes, settings={'setting': given[0]})
    template['stages'][0]['document']['exports'] = [
        {'id': 'data', 'input': 'tested', 'format': 'csv', 'association': association}]
    return template


def outline_document():
    """An optionless outline of a wavelet with a swept upstream extent."""
    template = workflow(node('source', 'wavelet', extent={'$expr': 'extent'}),
                        node('tested', 'outline', 'source'),
                        settings={'extent': [-1, 2, -3, 4, -5, 6]})
    template['stages'][0]['document']['exports'] = [
        {'id': 'points', 'input': 'tested', 'format': 'csv', 'association': 'POINTS'},
        {'id': 'edges', 'input': 'tested', 'format': 'vtp'}]
    return template


class SourceDeclarations(unittest.TestCase):
    """Invalid options fault at their exact document location without ParaView."""

    def test_outline_declaration_and_fault(self):
        declaration = VOCABULARY['outline']
        self.assertEqual(declaration['native'], 'Outline')
        self.assertEqual(declaration['options'], {})
        self.assertEqual(declaration['inputs'], {'input': 'Input'})
        self.assertTrue(declaration['meaning'].endswith('.'))
        self.assertIn('Outline', declaration['search'])
        template = outline_document()
        self.assertEqual(check(template, readiness=False), [])
        template['stages'][0]['document']['nodes'][1]['options']['radius'] = 1
        problems = check(template, readiness=False)
        self.assertEqual([(problem['code'], problem['location']) for problem in problems],
                         [('INVALID_OPTION', '/stages/0/document/nodes/1/options')])

    def test_declarations_and_faults(self):
        for operation, (option, _, upstream, fixed, _) in CASES.items():
            with self.subTest(operation=operation):
                self.assertIn(operation, VOCABULARY)
                self.assertTrue(VOCABULARY[operation]['meaning'].endswith('.'))
                template = document(operation)
                options = template['stages'][0]['document']['nodes'][-1]['options']
                options[option] = {'invalid': True}
                problems = check(template, readiness=False)
                self.assertEqual(len(problems), 1, problems)
                self.assertEqual(problems[0]['code'], 'INVALID_OPTION')
                self.assertEqual(problems[0]['location'],
                                 f'/stages/0/document/nodes/{len(upstream)}/options/{option}')


@unittest.skipIf(missing(), missing())
class SourceAcceptance(unittest.TestCase):
    """Each own-option sweep changes exported data and gives identical files alone."""

    def test_outline_alone_against_together(self):
        folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        extents = [[-1, 2, -3, 4, -5, 6], [-2, 3, -4, 5, -6, 7]]
        parameters = {'version': 'schemaxis.parameters/1',
                      'settings': {'extent': values(*extents)}}
        together, alone = alone_against_together(self, outline_document(), parameters, folder)
        self.assertEqual((together['summary']['run'], together['summary']['starts'], alone), (2, 1, 2))
        outputs = folder / 'together' / 'outputs' / 'view'
        tables = sorted(outputs.glob('points*.csv'))
        self.assertEqual(len(tables), 2)
        actual = set()
        for table in tables:
            with table.open() as handle:
                rows = list(csv.DictReader(handle))
            corners = frozenset(tuple(float(row[f'Points:{dimension}']) for dimension in range(3))
                                for row in rows)
            self.assertEqual(len(rows), 8)
            self.assertEqual(len(corners), 8)
            actual.add(corners)
        expected = {frozenset(itertools.product(extent[0:2], extent[2:4], extent[4:6]))
                    for extent in extents}
        self.assertEqual(actual, expected)
        meshes = sorted(outputs.glob('edges*.vtp'))
        self.assertEqual(len(meshes), 2)
        for mesh in meshes:
            header = mesh.read_bytes().split(b'<AppendedData', 1)[0]
            self.assertEqual(re.findall(rb'NumberOfLines="(\d+)"', header), [b'12'])

    def test_every_operation_alone_against_together(self):
        folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        for operation, (_, given, _, _, _) in CASES.items():
            with self.subTest(operation=operation):
                parameters = {'version': 'schemaxis.parameters/1',
                              'settings': {'setting': values(*given)}}
                destination = folder / operation
                together, alone = alone_against_together(self, document(operation), parameters, destination)
                self.assertEqual((together['summary']['run'], together['summary']['starts'], alone), (2, 1, 2))
                tables = sorted((destination / 'together' / 'outputs' / 'view').glob('data*.csv'))
                self.assertEqual(len(tables), 2)
                self.assertNotEqual(tables[0].read_text(), tables[1].read_text(),
                                    f'{operation}: changing its own option must change coordinates, arrays or samples')


if __name__ == '__main__':
    unittest.main()
