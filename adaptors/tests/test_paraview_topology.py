# Copyright (C) 2026 David L. F. Gaden.
"""ParaView's multi-input and topology operations (`topologyFilters.json`). Layer 3 faults,
without ParaView: each is declared and refuses an invalid document with a code and a location.
Layer 2 acceptance, with ParaView: each is run with one
of its own options swept over two values, together and one value at a time. Set
SCHEMAXIS_PARAVIEW to ParaView's pvpython where it is not on the search path; the tests that
need it are skipped without it. The data is generated here: a wavelet, a small OpenFOAM case
and a few small VTK files."""
import csv
import math
import pathlib
import shutil
import tempfile
import unittest
from xml.etree import ElementTree

from acceptance import alone_against_together
from schemaxis_core import Fault, check, register, run
from schemaxis_adaptors.paraview import TYPES, VOCABULARY, ParaView

register(ParaView())
OPERATIONS = ['extractBlock', 'group', 'merge', 'append', 'surface', 'streamTracer', 'tube', 'clean', 'cleanGrid',
              'delaunay3D', 'delaunay2D', 'connectivity', 'decimate', 'smooth', 'resample', 'featureEdges',
              'extractSubset']
HEADER = 'FoamFile\n{\n    version 2.0;\n    format ascii;\n    class %s;\n    object %s;\n}\n\n'
CASE_FACES = [(1, 4, 10, 7), (0, 6, 9, 3), (2, 5, 11, 8), (0, 3, 4, 1), (6, 7, 10, 9), (0, 1, 7, 6), (3, 9, 10, 4),
              (1, 4, 5, 2), (7, 8, 11, 10), (1, 2, 8, 7), (4, 10, 11, 5)]
CASE_OWNER = [0, 0, 1, 0, 0, 0, 0, 1, 1, 1, 1]
CASE_PATCHES = [('inlet', 'patch', 1, 1), ('outlet', 'patch', 1, 2), ('walls', 'wall', 8, 3)]


def values(*given):
    return {'$analytic': {'type': 'values', 'values': list(given)}}


def workflow(*nodes, exports=(), **variables):
    document = {'version': 'schemaxis/1', 'nodes': list(nodes), 'exports': list(exports)}
    return {'version': 'schemaxis.workflow/2', **variables, 'stages': [{'id': 'view', 'document': document}]}


def missing():
    try:
        ParaView().locate()
    except Fault as fault:
        return fault.message


def grid(path, points, cells, kind, vectors=None):
    """Write a VTK XML unstructured grid of cells of one kind (12 hexahedron, 24 quadratic tetrahedron)."""
    flat = lambda rows: ' '.join(str(part) for row in rows for part in row)
    array = lambda kind, name, count, rows: (f'<DataArray type="{kind}" Name="{name}" NumberOfComponents="{count}" '
                                             f'format="ascii">{rows}</DataArray>\n')
    size = len(cells[0])
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write('<?xml version="1.0"?>\n<VTKFile type="UnstructuredGrid" version="1.0">\n<UnstructuredGrid>\n')
        handle.write(f'<Piece NumberOfPoints="{len(points)}" NumberOfCells="{len(cells)}">\n<PointData>\n')
        handle.write(array('Float64', 'U', 3, flat(vectors)) if vectors else '')
        handle.write('</PointData>\n<Points>\n' + array('Float64', 'Points', 3, flat(points)) + '</Points>\n<Cells>\n')
        handle.write(array('Int64', 'connectivity', 1, flat(cells)))
        handle.write(array('Int64', 'offsets', 1, ' '.join(str(size * (index + 1)) for index in range(len(cells)))))
        handle.write(array('UInt8', 'types', 1, ' '.join([str(kind)] * len(cells))) + '</Cells>\n</Piece>\n')
        handle.write('</UnstructuredGrid>\n</VTKFile>\n')


def lattice(count, corner=(0, 0, 0), spacing=1.0, shake=0.0):
    """Points and hexahedra of a block of `count` cells along each axis, the points moved a little
    by a fixed amount so that no four lie on one circle."""
    sizes = [part + 1 for part in count]
    points = [(corner[0] + (i + shake * math.sin(7 * (i + 3 * j + 5 * k))) * spacing,
               corner[1] + (j + shake * math.cos(5 * (i + 2 * j + 3 * k))) * spacing,
               corner[2] + (k + shake * math.sin(3 * (2 * i + j + 7 * k))) * spacing)
              for k in range(sizes[2]) for j in range(sizes[1]) for i in range(sizes[0])]
    place = lambda i, j, k: i + sizes[0] * (j + sizes[1] * k)
    cells = [(place(i, j, k), place(i + 1, j, k), place(i + 1, j + 1, k), place(i, j + 1, k),
              place(i, j, k + 1), place(i + 1, j, k + 1), place(i + 1, j + 1, k + 1), place(i, j + 1, k + 1))
             for k in range(count[2]) for j in range(count[1]) for i in range(count[0])]
    return points, cells


def make_data(folder):
    """The files the tests read: a shaken block with a velocity, two separate blocks, one quadratic
    tetrahedron, and a case of two cells with the patches inlet, outlet and walls."""
    points, cells = lattice((4, 4, 4), spacing=0.25, shake=0.08)
    grid(folder / 'block.vtu', points, cells, 12, [(1.0, 0.3 * (y - 0.5), 0.0) for x, y, z in points])
    points, cells = lattice((1, 1, 1))
    more, extra = lattice((2, 1, 1), corner=(3, 0, 0))
    grid(folder / 'pieces.vtu', points + more, cells + [[part + len(points) for part in cell] for cell in extra], 12)
    corners = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
    edges = [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)]
    middles = [tuple((corners[a][axis] + corners[b][axis]) / 2 for axis in range(3)) for a, b in edges]
    middles[1] = (0.7, 0.7, -0.1)
    grid(folder / 'curved.vtu', corners + middles, [list(range(10))], 24)
    mesh = folder / 'case' / 'constant' / 'polyMesh'
    mesh.mkdir(parents=True)
    (folder / 'case' / '0').mkdir()
    (folder / 'case' / 'case.foam').write_text('')
    rows = lambda name, kind, items: (mesh / name).write_text(HEADER % (kind, name) + f'{len(items)}\n(\n' + ''.join(
        f'{item}\n' for item in items) + ')\n')
    rows('points', 'vectorField', [f'({i} {j} {k})' for k in (0, 1) for j in (0, 1) for i in (0, 1, 2)])
    rows('faces', 'faceList', ['4(%d %d %d %d)' % face for face in CASE_FACES])
    rows('owner', 'labelList', CASE_OWNER)
    rows('neighbour', 'labelList', [1])
    patches = ''.join(f'    {name}\n    {{\n        type {kind};\n        nFaces {count};\n        startFace {start};\n'
                      '    }\n' for name, kind, count, start in CASE_PATCHES)
    (mesh / 'boundary').write_text(HEADER % ('polyBoundaryMesh', 'boundary') + f'3\n(\n{patches})\n')
    (folder / 'case' / '0' / 'p').write_text(HEADER % ('volScalarField', 'p') + 'dimensions [0 2 -2 0 0 0 0];\n'
                                             'internalField nonuniform List<scalar> 2(1 3);\nboundaryField\n{\n'
                                             '    ".*" { type zeroGradient; }\n}\n')


WAVELET = {'id': 'data', 'filter': 'wavelet'}
ROWS = ('POINTS', 'CELLS', 'ARRAYS')
REGIONS = ['internalMesh', 'patch/inlet', 'patch/outlet', 'patch/walls']


def node(identity, name, source=None, **options):
    """A node of `name`, on the node or nodes `source` names, with `options`."""
    inputs = source if isinstance(source, dict) else {'input': source} if source else {}
    return {'id': identity, 'filter': name, 'inputs': inputs, **({'options': options} if options else {})}


def cases(data):
    """Each operation's nodes, the last being the one the table is read from; the variable the
    option under test is set from, with its two values; what is read, and how the first value
    compares with the second. What is read is the number of POINTS or CELLS rows exported from the
    last node, ARRAYS for the rows of its own cell fields, or a column of the table of its totals.
    '=' means the same number and different rows."""
    pieces = node('data', 'readUnstructuredGrid', files=[str(data / 'pieces.vtu')])
    block = node('data', 'readUnstructuredGrid', files=[str(data / 'block.vtu')])
    foam = node('data', 'readOpenFOAM', file=str(data / 'case' / 'case.foam'), regions=REGIONS)
    flat = node('cut', 'slice', 'data', origin=[0, 0, 0.3], normal=[0, 0, 1])
    slant = node('cut', 'slice', 'data', origin=[0.3, 0, 0], normal=[1, 1, 1])
    again = node('cut2', 'slice', 'data', origin=[0, 0, 0.3], normal=[1, 1, 1])
    seed = node('seed', 'slice', 'data', origin=[0.3, 0, 0], normal=[1, 0, 0])
    return {
        'extractBlock': ([foam, node('op', 'extractBlock', 'data', selectors={'$expr': 'selectors'})],
                         ('selectors', ['/Root/internalMesh'], ['/Root/boundary/walls']), 'CELLS', '<'),
        'group': ([WAVELET, flat, again, node('op', 'group', {'input': ['cut', 'cut2']}, names={'$expr': 'names'}),
                   node('first', 'extractBlock', 'op', selectors=['/Root/first']), node('whole', 'merge', 'first')],
                  ('names', ['first', 'second'], ['second', 'first']), 'CELLS', '<'),
        'merge': ([foam, node('op', 'merge', 'data', mergePoints={'$expr': 'joined'})],
                  ('joined', True, False), 'POINTS', '<'),
        'append': ([WAVELET, flat, node('op', 'append', {'input': ['cut', 'data']}, output={'$expr': 'output'})],
                   ('output', 'Polygonal Mesh', 'Unstructured Grid'), 'CELLS', '<'),
        'surface': ([node('data', 'readUnstructuredGrid', files=[str(data / 'curved.vtu')]),
                     node('op', 'surface', 'data', subdivision={'$expr': 'level'})], ('level', 0, 3), 'CELLS', '<'),
        'streamTracer': ([block, seed, node('op', 'streamTracer', {'input': 'data', 'seed': 'seed'},
                                            vectors=['POINTS', 'U'], maximumLength={'$expr': 'length'})],
                         ('length', 0.2, 0.4), 'Length', '<'),
        'tube': ([block, seed, node('lines', 'streamTracer', {'input': 'data', 'seed': 'seed'},
                                    vectors=['POINTS', 'U'], maximumLength=1),
                  node('op', 'tube', 'lines', radius={'$expr': 'radius'})], ('radius', 0.01, 0.03), 'Area', '<'),
        'clean': ([WAVELET, flat, node('op', 'clean', 'cut', tolerance={'$expr': 'tolerance'})],
                  ('tolerance', 0, 0.1), 'POINTS', '>'),
        'cleanGrid': ([WAVELET, flat, node('op', 'cleanGrid', 'cut', tolerance={'$expr': 'tolerance'})],
                      ('tolerance', 0, 0.1), 'POINTS', '>'),
        'delaunay3D': ([block, node('op', 'delaunay3D', 'data', alpha={'$expr': 'alpha'})],
                       ('alpha', 0, 0.25), 'Volume', '>'),
        'delaunay2D': ([block, node('cut', 'slice', 'data', origin=[0, 0, 0.37], normal=[0, 0, 1]),
                        node('op', 'delaunay2D', 'cut', alpha={'$expr': 'alpha'})], ('alpha', 0, 0.18), 'Area', '>'),
        'connectivity': ([pieces, node('op', 'connectivity', 'data', mode={'$expr': 'mode'})],
                         ('mode', 'Extract All Regions', 'Extract Largest Region'), 'CELLS', '>'),
        'decimate': ([WAVELET, slant, node('op', 'decimate', 'cut', reduction={'$expr': 'reduction'})],
                     ('reduction', 0.2, 0.8), 'POINTS', '>'),
        'smooth': ([WAVELET, slant, node('op', 'smooth', 'cut', iterations={'$expr': 'iterations'})],
                   ('iterations', 0, 30), 'POINTS', '='),
        'resample': ([WAVELET, flat, node('mesh', 'cellSize', 'cut'),
                      node('op', 'resample', {'input': 'data', 'mesh': 'mesh'}, passCellArrays={'$expr': 'passing'})],
                     ('passing', False, True), 'ARRAYS', '='),
        'featureEdges': ([block, node('skin', 'surface', 'data'),
                          node('op', 'featureEdges', 'skin', angle={'$expr': 'angle'})],
                         ('angle', 30, 100), 'Length', '>'),
        'extractSubset': ([WAVELET, node('op', 'extractSubset', 'data', extent={'$expr': 'extent'})],
                          ('extent', [-10, 0, -10, 0, -10, 0], [-10, 10, -10, 10, -10, 10]), 'CELLS', '<'),
    }


def sweep(data, name):
    """The template and parameters of one case: its nodes, what is read from the last of them, and
    the sweep of its variable over its two values."""
    nodes, (variable, first, second), read, _ = cases(data)[name]
    kind = 'settings' if type(first) in (int, float) else 'definitions'
    last = nodes[-1]['id']
    if read == 'ARRAYS':
        tail, exports = [], [{'id': 'rows', 'input': last, 'format': 'csv', 'association': 'CELLS'}]
    elif read in ROWS:
        tail, exports = [node('size', 'cellSize', last)], [
            {'id': 'rows', 'input': 'size', 'format': 'csv', 'association': read}]
    else:
        tail, exports = [node('size', 'cellSize', last), node('sum', 'integrate', 'size')], []
    template = workflow(*nodes, *tail, exports=exports, **{kind: {variable: first}})
    return template, {'version': 'schemaxis.parameters/1', kind: {variable: values(first, second)}}


def measured(record, read):
    """What is read of each state's file of a run together, and the text of the files."""
    kind = 'rows' if read in ROWS else 'sum'
    texts = [(pathlib.Path(record['folder']) / state['view'][kind]).read_text() for state in record['states']]
    if kind == 'rows':
        return [len(text.splitlines()) - 1 for text in texts], texts
    return [float(dict(zip(*(line.split(',') for line in text.splitlines()[:2])))[f'"{read}"'])
            for text in texts], texts


class Declarations(unittest.TestCase):
    """Without ParaView: the declarations, and the faults of a document that breaks them."""

    @classmethod
    def setUpClass(cls):
        cls.data = pathlib.Path(tempfile.mkdtemp())
        make_data(cls.data)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.data)

    def test_every_operation_is_declared_with_its_meaning_and_what_it_sets(self):
        for name in OPERATIONS:
            with self.subTest(operation=name):
                operation = VOCABULARY[name]
                self.assertTrue(operation['native'] and operation['meaning'] and operation['search'])
                for option in operation['options'].values():
                    self.assertTrue(option['type'] in TYPES and option['sets'] and option['meaning'])

    def test_every_template_is_valid(self):
        for name in OPERATIONS:
            with self.subTest(operation=name):
                self.assertEqual(check(*sweep(self.data, name), readiness=False), [])

    def faults(self, name, change):
        """The code and location of each fault in the case's template once `change` is made to the
        node under test, with that node's index."""
        template, parameters = sweep(self.data, name)
        nodes = template['stages'][0]['document']['nodes']
        index = [one['id'] for one in nodes].index('op')
        change(nodes[index])
        problems = check(template, parameters, readiness=False)
        return [(problem['code'], problem['location']) for problem in problems], f'/stages/0/document/nodes/{index}'

    def test_a_wrong_value_for_the_swept_option_is_a_fault_at_that_option(self):
        for name in OPERATIONS:
            variable = cases(self.data)[name][1][0]
            option = [option for one in cases(self.data)[name][0] if one['id'] == 'op'
                      for option, value in one['options'].items() if value == {'$expr': variable}][0]
            with self.subTest(operation=name):
                found, place = self.faults(name, lambda one: one['options'].update({option: {'a': 1}}))
                self.assertEqual(found, [('INVALID_OPTION', f'{place}/options/{option}')])

    def test_an_option_that_is_required_cannot_be_left_out(self):
        for name in ('extractBlock', 'streamTracer', 'extractSubset'):
            with self.subTest(operation=name):
                found, place = self.faults(name, lambda one: one['options'].clear())
                self.assertEqual(found, [('INVALID_OPTION', f'{place}/options')])

    def test_a_port_takes_one_node_or_a_list_as_it_is_declared(self):
        for name, port, wrong in (('group', 'input', 'data'), ('append', 'input', 'data'),
                                  ('streamTracer', 'seed', ['seed']), ('resample', 'mesh', [])):
            with self.subTest(operation=name):
                found, place = self.faults(name, lambda one: one['inputs'].update({port: wrong}))
                self.assertEqual(found, [('INVALID_INPUT', f'{place}/inputs')])


def surfaces(name):
    """A case of an operation with no options: generated planes, the second one `resolution` cells
    long, the operation on them, and the VTP export of its result."""
    plane = lambda identity, **options: node(identity, 'plane', **options)
    second = plane('second', origin=[3, 0, 0], point1=[4, 0, 0], point2=[3, 1, 0], xResolution={'$expr': 'resolution'},
                   yResolution=1)
    first = plane('first', xResolution=1, yResolution=1)
    if name == 'appendGeometry':
        nodes = [first, second, node('op', name, {'input': ['first', 'second']})]
    else:
        nodes = [plane('first', xResolution={'$expr': 'resolution'}, yResolution=1), node('op', name, 'first')]
    template = workflow(*nodes, exports=[{'id': 'mesh', 'input': 'op', 'format': 'vtp'}], settings={'resolution': 1})
    return template, {'version': 'schemaxis.parameters/1', 'settings': {'resolution': values(1, 2)}}


class Optionless(unittest.TestCase):
    """Operations that have no option: Triangulate, ExtractEdges and AppendGeometry in ParaView 5.13.3."""
    COUNTS = {'triangulate': ({'NumberOfPolys': 2, 'NumberOfLines': 0}, {'NumberOfPolys': 4, 'NumberOfLines': 0}),
              'edges': ({'NumberOfPolys': 0, 'NumberOfLines': 4}, {'NumberOfPolys': 0, 'NumberOfLines': 7}),
              'appendGeometry': ({'NumberOfPolys': 2, 'NumberOfPoints': 8}, {'NumberOfPolys': 3, 'NumberOfPoints': 10})}

    def test_they_are_declared_without_options(self):
        for name in self.COUNTS:
            with self.subTest(operation=name):
                self.assertEqual(VOCABULARY[name]['options'], {})
                self.assertTrue(VOCABULARY[name]['meaning'] and VOCABULARY[name]['search'])
                self.assertEqual(check(*surfaces(name), readiness=False), [])

    def test_a_port_takes_one_node_or_a_list_as_it_is_declared(self):
        for name, wrong in (('triangulate', ['first']), ('edges', {}), ('appendGeometry', 'first')):
            with self.subTest(operation=name):
                template, parameters = surfaces(name)
                nodes = template['stages'][0]['document']['nodes']
                nodes[-1]['inputs'] = {'input': wrong}
                problems = check(template, parameters, readiness=False)
                self.assertEqual([(problem['code'], problem['location']) for problem in problems],
                                 [('INVALID_INPUT', f'/stages/0/document/nodes/{len(nodes) - 1}/inputs')])

    @unittest.skipIf(missing(), missing())
    def test_what_each_makes_is_the_same_alone_and_together_with_fewer_starts(self):
        for name, wanted in self.COUNTS.items():
            with self.subTest(operation=name):
                folder = pathlib.Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, folder)
                together, alone = alone_against_together(self, *surfaces(name), folder)
                self.assertEqual((together['summary']['run'], together['summary']['starts'], alone), (2, 1, 2))
                for state, expected in zip(together['states'], wanted):
                    piece = ElementTree.parse(pathlib.Path(together['folder']) / state['view']['mesh']).find('.//Piece')
                    self.assertEqual({key: int(piece.get(key)) for key in expected}, expected)


@unittest.skipIf(missing(), missing())
class SliceTopology(unittest.TestCase):
    """Measure the cells produced by the plane cut and both of its topology options."""

    def test_triangulate_splits_cut_polygons_and_crinkle_preserves_whole_cells(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = pathlib.Path(temporary)
            source = folder / 'block.vtu'
            grid(source, *lattice((3, 2, 1)), 12)
            template = workflow(
                node('source', 'readUnstructuredGrid', files=[str(source)]),
                node('cut', 'slice', 'source', origin=[0.25, 0, 0], normal=[1, 0, 0],
                     crinkle={'$expr': 'whole'}, triangulate={'$expr': 'triangles'}),
                node('measure', 'cellSize', 'cut', area=True, volume=True),
                exports=[{'id': 'table', 'input': 'measure', 'format': 'csv', 'association': 'CELLS'}],
                settings={'whole': False, 'triangles': False})
            parameters = {'version': 'schemaxis.parameters/1',
                          'settings': {'whole': values(False, True), 'triangles': values(False, True)}}
            result = run(template, parameters, folder=folder / 'trial')
            self.assertEqual(result['status'], 'complete', result)
            self.assertEqual((result['summary']['run'], result['summary']['starts']), (4, 1))

            # Cell type, area and volume for each cut intersecting two of the six unit cubes.
            expected = {
                ('false', 'false'): [(9, 1, 0)] * 2,   # VTK_QUAD
                ('false', 'true'): [(5, 0.5, 0)] * 4,  # VTK_TRIANGLE
                ('true', 'false'): [(12, 0, 1)] * 2,   # VTK_HEXAHEDRON
                ('true', 'true'): [(12, 0, 1)] * 2,
            }
            for (whole, triangles), cells in expected.items():
                with self.subTest(whole=whole, triangles=triangles):
                    table = folder / 'trial' / 'outputs' / 'view' / f'table__whole_{whole}__triangles_{triangles}.csv'
                    with table.open(newline='', encoding='utf-8') as handle:
                        measured = [(int(row['Cell Type']), float(row['Area']), float(row['Volume']))
                                    for row in csv.DictReader(handle)]
                    self.assertEqual(measured, cells)


@unittest.skipIf(missing(), missing())
class Topology(unittest.TestCase):
    """With ParaView, on generated data: the test each operation is accepted by. Its option is swept
    over two values, the files are the same alone and together, together takes one start and alone
    two, the open filter is changed and not made again, and the two values give different rows."""

    @classmethod
    def setUpClass(cls):
        cls.data = pathlib.Path(tempfile.mkdtemp())
        make_data(cls.data)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.data)

    def setUp(self):
        self.folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def test_every_operation(self):
        for name in OPERATIONS:
            with self.subTest(operation=name):
                template, parameters = sweep(self.data, name)
                together, alone = alone_against_together(self, template, parameters, self.folder / name)
                self.assertEqual((together['summary']['run'], together['summary']['starts'], alone), (2, 1, 2))
                made = sorted(line for log in (self.folder / name / 'together' / 'jobs').glob('*.log')
                              for line in log.read_text().splitlines() if line.startswith('made'))
                ids = [one['id'] for one in template['stages'][0]['document']['nodes']]
                self.assertEqual(made, sorted([f'made {ids}', 'made []']))
                read, relation = cases(self.data)[name][2:]
                numbers, texts = measured(together, read)
                self.assertNotEqual(texts[0], texts[1])
                self.assertTrue({'<': numbers[0] < numbers[1], '>': numbers[0] > numbers[1],
                                 '=': numbers[0] == numbers[1]}[relation], f'{read} {numbers}')


if __name__ == '__main__':
    unittest.main()
