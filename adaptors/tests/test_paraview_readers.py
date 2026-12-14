# Copyright (C) 2026 David L. F. Gaden.
"""Layers 2 and 3: reader payloads agree alone and together (design 7.6)."""
import csv
import io
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

from acceptance import alone_against_together
from schemaxis_core import Fault, Session, check, compare, plan, register
from schemaxis_adaptors.paraview import ParaView, VOCABULARY
from test_paraview import missing, values, workflow

register(ParaView())

FORMATS = {
    'readSurface': ('vtp', 'XMLPolyDataReader'),
    'readUnstructuredGrid': ('vtu', 'XMLUnstructuredGridReader'),
    'readParallelPolyData': ('pvtp', 'XMLPartitionedPolydataReader'),
    'readParallelUnstructuredGrid': ('pvtu', 'XMLPartitionedUnstructuredGridReader'),
    'readImageData': ('vti', 'XMLImageDataReader'),
    'readStructuredGrid': ('vts', 'XMLStructuredGridReader'),
    'readRectilinearGrid': ('vtr', 'XMLRectilinearGridReader'),
    'readMultiBlock': ('vtm', 'XMLMultiBlockDataReader'),
    'readSTL': ('stl', 'STLReader'),
    'readPLY': ('ply', 'PLYReader'),
}

GENERATE = '''import os, sys
from vtkmodules.all import *
from paraview import simple
folder = sys.argv[1]
for scale in (1, 2):
    points = vtkPoints()
    for p in ((0,0,0), (scale,0,0), (0,scale,0), (0,0,scale)):
        points.InsertNextPoint(*p)
    grid = vtkUnstructuredGrid()
    grid.SetPoints(points)
    grid.InsertNextCell(VTK_TETRA, 4, [0,1,2,3])
    surface = vtkPolyData()
    surface.SetPoints(points)
    cells = vtkCellArray()
    cells.InsertNextCell(3, [0,1,2])
    surface.SetPolys(cells)
    image = vtkImageData()
    image.SetDimensions(2,2,2)
    image.SetSpacing(scale,scale,scale)
    structured = vtkStructuredGrid()
    structured.SetDimensions(2,2,2)
    cube = vtkPoints()
    for z in (0,scale):
        for y in (0,scale):
            for x in (0,scale):
                cube.InsertNextPoint(x,y,z)
    structured.SetPoints(cube)
    rect = vtkRectilinearGrid()
    rect.SetDimensions(2,2,2)
    coordinates = vtkDoubleArray()
    coordinates.InsertNextValue(0)
    coordinates.InsertNextValue(scale)
    rect.SetXCoordinates(coordinates)
    rect.SetYCoordinates(coordinates)
    rect.SetZCoordinates(coordinates)
    blocks = vtkMultiBlockDataSet()
    blocks.SetBlock(0, grid)
    formats = [('vtp',vtkXMLPolyDataWriter,surface), ('vtu',vtkXMLUnstructuredGridWriter,grid),
               ('pvtp',vtkXMLPPolyDataWriter,surface), ('pvtu',vtkXMLPUnstructuredGridWriter,grid),
               ('vti',vtkXMLImageDataWriter,image), ('vts',vtkXMLStructuredGridWriter,structured),
               ('vtr',vtkXMLRectilinearGridWriter,rect), ('vtm',vtkXMLMultiBlockDataWriter,blocks),
               ('stl',vtkSTLWriter,surface), ('ply',vtkPLYWriter,surface)]
    for extension, constructor, data in formats:
        writer = constructor()
        path = os.path.join(folder, str(scale) + '.' + extension)
        writer.SetFileName(path)
        writer.SetInputData(data)
        assert writer.Write() == 1, extension
        reader = simple.OpenDataFile(path)
        reader.UpdatePipeline()
        assert reader.GetDataInformation().GetNumberOfCells() > 0, extension
        simple.Delete(reader)
'''


class ReaderDeclarations(unittest.TestCase):
    """Invalid filenames fail at their precise document location without ParaView."""

    def test_a_time_is_a_number_or_the_latest_or_the_first_stored(self):
        def faults(time):
            template = workflow({'id': 'data', 'filter': 'readOpenFOAM', 'options': {'file': 'case.foam'}})
            template['stages'][0]['document']['time'] = time
            return [(fault['code'], fault['location']) for fault in check(template, readiness=False)]
        self.assertEqual([faults(time) for time in (0.8, 'latest', 'first')], [[], [], []])
        self.assertEqual(faults('newest'), faults([1]))
        self.assertEqual(faults('newest'), [('INVALID_OPTION', '/stages/0/document/time')])
        with tempfile.TemporaryDirectory() as folder:
            for part in ('constant/polyMesh', '0', '0.5', '2', '10'):
                os.makedirs(os.path.join(folder, part))
                pathlib.Path(folder, part, 'U').write_text(part)
            document = {'nodes': [{'id': 'data', 'filter': 'readOpenFOAM', 'options': {'file': 'case.foam'}}]}
            read = {time: sorted(os.path.relpath(path, folder).split(os.sep)[0]
                                 for path in ParaView().files({**document, 'time': time}, folder).values())
                    for time in ('latest', 'first', 2.2)}
        self.assertEqual(read, {'latest': ['10', 'case.foam', 'constant'], 'first': ['0.5', 'case.foam', 'constant'],
                                2.2: ['2', 'case.foam', 'constant']})

    def test_a_selection_of_several_times_is_a_sweep_of_the_times_stored(self):
        def asked(time, source='case.foam'):
            template = workflow({'id': 'data', 'filter': 'readOpenFOAM', 'options': {'file': source}})
            template['stages'][0]['document']['time'] = time
            return template
        forms = {'all': [0.5, 2, 10], '{"latest": 2}': [2, 10], '{"first": 1}': [0.5],
                 '{"values": [1, 99]}': [0.5, 10], '{"valueRange": [1, 10]}': [2, 10],
                 '{"indices": [0, -1]}': [0.5, 10], '{"indexRange": [1, 2]}': [2, 10]}
        with tempfile.TemporaryDirectory() as folder:
            for part in ('constant/polyMesh', '0', '0.5', '2', '10'):
                os.makedirs(os.path.join(folder, part))
            for form, times in forms.items():
                checked = plan(asked(form if form == 'all' else json.loads(form)))
                self.assertEqual((checked.states, checked.pending), (1, {'view'}), form)
                document = checked.document['stages'][0]['document']
                self.assertEqual(ParaView().selected(document, folder, ''), {'/time': times}, form)
            with self.assertRaises(Fault) as raised:
                ParaView().selected({**document, 'time': {'latest': 4}}, folder, '/here')
            self.assertEqual((raised.exception.code, raised.exception.location), ('TIMES_NOT_STORED', '/here/time'))
        for time in ('every', {'last': 2}, {'latest': 'two'}, {'latest': 1, 'first': 1}):
            self.assertEqual([(fault['code'], fault['location']) for fault in check(asked(time), readiness=False)],
                             [('INVALID_OPTION', '/stages/0/document/time')], time)
        other = workflow({'id': 'data', 'filter': 'readSTL', 'options': {'files': ['a.stl']}})
        other['stages'][0]['document']['time'] = 'all'
        self.assertEqual([fault['location'] for fault in check(other, readiness=False)], ['/stages/0/document/time'])

    def test_times_that_an_earlier_stage_declares_are_selected_before_the_run(self):
        def after(time):
            template = workflow({'id': 'data', 'filter': 'readOpenFOAM',
                                 'options': {'file': {'$expr': "stages.solve.case + '/case.foam'"}}})
            template['stages'][0]['document']['time'] = time
            template['stages'].insert(0, {'id': 'solve', 'document': {
                'version': 'schemaxis.command/1', 'command': ['true'],
                'outputs': {'case': {'path': 'case', 'type': 'folder', 'times': [0, 5, 10]}}}})
            return template
        checked = plan(after({'latest': 2}))
        self.assertEqual((checked.states, checked.pending, [job.values for job in checked.jobs.values()][1:]),
                         (2, set(), [[{'time': 5}], [{'time': 10}]]))
        self.assertEqual([(fault['code'], fault['location']) for fault in check(after({'latest': 3}), readiness=False)],
                         [('TIMES_NOT_STORED', '/stages/1/document/time')])

    def test_declarations_and_fault_locations(self):
        for name in [*FORMATS, 'readOpenFOAM']:
            with self.subTest(reader=name):
                self.assertIn(name, VOCABULARY)
                option = 'file' if name == 'readOpenFOAM' else 'files'
                bad = 3 if option == 'file' else []
                faults = check(workflow({'id': 'data', 'filter': name, 'options': {option: bad}}),
                               readiness=False)
                self.assertEqual(len(faults), 1)
                self.assertEqual(faults[0]['code'], 'INVALID_OPTION')
                self.assertEqual(faults[0]['location'], '/stages/0/document/nodes/0/options/' + option)


    def test_only_declared_series_accept_multiple_files(self):
        for reader, accepted in (('readSurface', False), ('readImageData', True)):
            with self.subTest(reader=reader):
                faults = check(workflow({'id': 'data', 'filter': reader,
                                        'options': {'files': ['first.vti', 'second.vti']}}),
                               readiness=False)
                if accepted:
                    self.assertEqual(faults, [])
                else:
                    self.assertEqual([fault['code'] for fault in faults], ['INVALID_OPTION'])
                    self.assertEqual(faults[0]['location'], '/stages/0/document/nodes/0/options/files')

    def test_companion_contents_are_bound_recursively(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            (root / 'outer.vtm').write_text('<VTKFile><DataSet file="inner.pvtu"/></VTKFile>')
            (root / 'inner.pvtu').write_text('<VTKFile><Piece Source="piece.vtu"/></VTKFile>')
            (root / 'piece.vtu').write_text('<VTKFile/>')
            document = workflow({'id': 'data', 'filter': 'readMultiBlock',
                                 'options': {'files': ['outer.vtm']}})['stages'][0]['document']
            bound = ParaView().files(document, temporary)
            self.assertEqual(set(bound.values()), {str(root / name) for name in
                                                   ('outer.vtm', 'inner.pvtu', 'piece.vtu')})


@unittest.skipIf(missing(), missing())
class ReaderPayloads(unittest.TestCase):
    """Deterministic meshes vary in area or volume when the filename is swept."""

    def setUp(self):
        self.folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def test_generated_formats(self):
        script = self.folder / 'generate.py'
        script.write_text(GENERATE)
        subprocess.run([ParaView().locate()['program'], str(script), str(self.folder)], check=True)
        for name, (extension, native) in FORMATS.items():
            with self.subTest(reader=name):
                self.assertEqual(VOCABULARY[name]['native'], native)
                template = workflow(
                    {'id': 'data', 'filter': name, 'options': {'files': [{'$expr': 'filename'}]}},
                    {'id': 'sum', 'filter': 'integrate', 'inputs': {'input': 'data'}},
                    settings={'filename': str(self.folder / ('1.' + extension))})
                parameters = {'version': 'schemaxis.parameters/1', 'settings': {
                    'filename': values(*(str(self.folder / (str(scale) + '.' + extension)) for scale in (1, 2)))}}
                payloads = self.accept_payload(template, parameters, self.folder / name)
                measure = 'Area' if extension in ('vtp', 'pvtp', 'stl', 'ply') else 'Volume'
                measured = sorted(float(next(csv.DictReader(io.StringIO(payload)))[measure])
                                  for payload in payloads)
                self.assertAlmostEqual(measured[1] / measured[0], 4 if measure == 'Area' else 8, delta=0.001)


    def test_changed_companion_volume_with_unchanged_manifest(self):
        script = self.folder / 'generate.py'
        script.write_text(GENERATE)
        subprocess.run([ParaView().locate()['program'], str(script), str(self.folder)], check=True)
        manifest = self.folder / '1.pvtu'
        before_manifest = manifest.read_bytes()
        template = workflow(
            {'id': 'data', 'filter': 'readParallelUnstructuredGrid', 'options': {'files': [str(manifest)]}},
            {'id': 'sum', 'filter': 'integrate', 'inputs': {'input': 'data'}})
        first_piece = self.folder / next(ET.parse(manifest).iter('Piece')).attrib['Source']
        second_piece = self.folder / next(ET.parse(self.folder / '2.pvtu').iter('Piece')).attrib['Source']
        with Session() as session:
            session.run(template, {'version': 'schemaxis.parameters/1'}, self.folder / 'piece-before')
            shutil.copyfile(second_piece, first_piece)
            after = session.run(template, {'version': 'schemaxis.parameters/1'}, self.folder / 'piece-after')
        self.assertEqual(after['summary']['starts'], 0)
        self.assertEqual(manifest.read_bytes(), before_manifest)
        before = next((self.folder / 'piece-before' / 'outputs' / 'view').glob('sum*.csv')).read_text()
        changed = next((self.folder / 'piece-after' / 'outputs' / 'view').glob('sum*.csv')).read_text()
        original_volume = float(next(csv.DictReader(io.StringIO(before)))['Volume'])
        changed_volume = float(next(csv.DictReader(io.StringIO(changed)))['Volume'])
        self.assertAlmostEqual(changed_volume / original_volume, 8, delta=0.001)

    def accept_payload(self, template, parameters, folder):
        together, alone = alone_against_together(self, template, parameters, folder)
        self.assertEqual((together['summary']['run'], together['summary']['starts'], alone), (2, 1, 2))
        payloads = [path.read_text() for path in (folder / 'together' / 'outputs' / 'view').glob('sum*.csv')]
        self.assertEqual(len(payloads), 2)
        self.assertNotEqual(payloads[0], payloads[1])
        self.assertTrue(all('Area' in payload or 'Volume' in payload for payload in payloads))
        return payloads

    @unittest.skipUnless(os.environ.get('SCHEMAXIS_R3_CASE'), 'SCHEMAXIS_R3_CASE is not set')
    def test_the_latest_and_the_first_time_are_the_ends_of_the_stored_times(self):
        case = pathlib.Path(os.environ['SCHEMAXIS_R3_CASE'])
        stored = sorted(float(folder.name) for folder in (case.parent / 'processor0').iterdir()
                        if folder.name.replace('.', '').isdigit() and float(folder.name))
        template = workflow(
            {'id': 'data', 'filter': 'readOpenFOAM', 'options': {
                'file': str(case), 'cellArrays': ['p'], 'regions': ['internalMesh']}},
            {'id': 'sum', 'filter': 'integrate', 'inputs': {'input': 'data'}})
        template['stages'][0]['document']['time'] = {'$expr': 'moment'}
        template['definitions'] = {'moment': values('latest', stored[-1], 'first', stored[0])}
        with Session() as session:
            record = session.run(template, folder=str(self.folder / 'moments'))
        tables = [(self.folder / 'moments' / stage['sum']).read_text()
                  for state in record['states'] for stage in state.values()]
        self.assertEqual((tables[0], tables[2], record['summary']['starts']), (tables[1], tables[3], 1))
        self.assertNotEqual(tables[0], tables[2])
        self.assertEqual([job['inputs'] for job in record['jobs'].values()][0],
                         [job['inputs'] for job in record['jobs'].values()][1])

    @unittest.skipUnless(os.environ.get('SCHEMAXIS_R3_CASE'), 'SCHEMAXIS_R3_CASE is not set')
    def test_every_time_stored_is_a_job_of_its_own_with_the_result_of_that_time_asked_for_alone(self):
        case = pathlib.Path(os.environ['SCHEMAXIS_R3_CASE'])
        stored = sorted(float(folder.name) for folder in (case.parent / 'processor0').iterdir()
                        if folder.name.replace('.', '').isdigit() and float(folder.name))
        template = workflow(
            {'id': 'data', 'filter': 'readOpenFOAM', 'options': {
                'file': str(case), 'cellArrays': ['p'], 'regions': ['internalMesh']}},
            {'id': 'sum', 'filter': 'integrate', 'inputs': {'input': 'data'}})
        template['stages'][0]['document']['time'] = 'all'
        with Session() as session:
            together = session.run(template, folder=str(self.folder / 'all'))
            self.assertEqual(together['summary'], {**together['summary'], 'states': len(stored), 'run': len(stored),
                                                   'starts': 1})
            self.assertEqual([job['sweepValues'] for job in together['plan']['jobs']],
                             [[{'time': time}] for time in stored])
            self.assertEqual(sorted(path.name for path in (self.folder / 'all' / 'outputs' / 'view').iterdir()),
                             sorted(f'sum__time_{time:g}.csv' for time in stored))
            for state, time in enumerate(stored):
                template['stages'][0]['document']['time'] = time
                alone = session.run(template, folder=str(self.folder / f'alone{state}'))
                self.assertEqual(compare(together, alone, [(state, 0)]), [], time)
        tables = {(self.folder / 'all' / state['view']['sum']).read_text() for state in together['states']}
        self.assertEqual(len(tables), len(stored))

    @unittest.skipUnless(os.environ.get('SCHEMAXIS_R3_CASE'), 'SCHEMAXIS_R3_CASE is not set')
    def test_openfoam_cell_fields(self):
        template = workflow(
            {'id': 'data', 'filter': 'readOpenFOAM', 'options': {
                'file': os.environ['SCHEMAXIS_R3_CASE'], 'cellArrays': {'$expr': 'fields'},
                'regions': ['internalMesh']}},
            {'id': 'sum', 'filter': 'integrate', 'inputs': {'input': 'data'}},
            definitions={'fields': ['p']})
        template['stages'][0]['document']['time'] = 0.8
        parameters = {'version': 'schemaxis.parameters/1', 'definitions': {'fields': values(['p'], ['U'])}}
        payloads = self.accept_payload(template, parameters, self.folder / 'foam')
        headers = [next(csv.reader(io.StringIO(payload))) for payload in payloads]
        self.assertEqual(sum('p' in header for header in headers), 1)
        self.assertEqual(sum('U:0' in header for header in headers), 1)


if __name__ == '__main__':
    unittest.main()
