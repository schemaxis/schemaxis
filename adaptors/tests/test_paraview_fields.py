# Copyright (C) 2026 David L. F. Gaden.
"""Layer 3 faults and layer 2 acceptance for field filters (design 5.3 and 5.5)."""
import csv
import pathlib
import shutil
import tempfile
import unittest

from acceptance import alone_against_together
from test_paraview import workflow, values, missing
from schemaxis_core import Fault, Session, check
from schemaxis_adaptors.paraview import VOCABULARY, ParaView


def node(identity, operation, source=None, **options):
    return {'id': identity, 'filter': operation, 'options': options,
            **({'inputs': {'input': source}} if source else {})}


def temporal_input(folder, names=('sample', 'sample')):
    """Two generated samples with known statistics, read as a native file series."""
    folder.mkdir()
    paths = []
    for time, name in enumerate(names):
        path = folder / f'sample_{time}.vti'
        samples = ' '.join(str(value + time * 10) for value in range(1, 9))
        path.write_text('<VTKFile type="ImageData" version="0.1" byte_order="LittleEndian">'
                        '<ImageData WholeExtent="0 1 0 1 0 1" Origin="0 0 0" Spacing="1 1 1">'
                        f'<Piece Extent="0 1 0 1 0 1"><PointData Scalars="{name}">'
                        f'<DataArray type="Float64" Name="{name}" format="ascii">{samples}'
                        '</DataArray></PointData><CellData/></Piece></ImageData></VTKFile>')
        paths.append(str(path))
    return [node('data', 'readImageData', files=paths)]


DATA = [node('data', 'wavelet'),
        node('derived', 'calculator', 'data', expression='RTData*2', result='twice')]
CASES = {
    'calculator': (DATA[:1], {'expression': 'RTData', 'result': 'answer'}, 'expression', ['RTData', 'RTData*2']),
    'contour': (DATA, {'field': ['POINTS', 'RTData'], 'values': [100]}, 'values', [[100], [180]]),
    'cellToPoint': (DATA + [node('linear', 'calculator', 'derived', expression='coordsX', result='linear'),
                            node('cells', 'pointToCell', 'linear')], {}, 'passCellData', [False, True]),
    'pointToCell': (DATA, {'allArrays': False}, 'arrays', [['RTData'], ['twice']]),
    'threshold': (DATA, {'field': ['POINTS', 'RTData'], 'lower': 0, 'upper': 100}, 'upper', [100, 200]),
    'warpVector': (DATA + [node('vector', 'calculator', 'derived', expression='coordsX*iHat+coordsY*jHat+coordsZ*kHat', result='motion')],
                   {'vectors': ['POINTS', 'motion']}, 'scale', [0.1, 0.5]),
    'warpScalar': (DATA, {'field': ['POINTS', 'RTData'], 'normal': [0, 0, 1], 'useNormal': True}, 'scale', [0.01, 0.1]),
    'gradient': (DATA + [node('linear', 'calculator', 'derived', expression='coordsX+2*coordsY+3*coordsZ', result='slope')], {'field': ['POINTS', 'slope']}, 'result', ['first', 'second']),
    'passArrays': (DATA, {}, 'pointArrays', [['RTData'], ['twice']]),
    'temporalStatistics': (DATA, {}, 'average', [False, True]),
    'probeLine': (DATA, {'start': [-8, 0, 0], 'end': [8, 0, 0]}, 'end', [[2, 0, 0], [8, 0, 0]])}


class FieldDeclarations(unittest.TestCase):
    def test_each_operation_loads_and_faults_at_the_bad_option(self):
        for operation, (before, options, option, given) in CASES.items():
            with self.subTest(operation=operation):
                self.assertIn(operation, VOCABULARY)
                bad = {**options, option: None}
                problems = check(workflow(*before, node('tested', operation, before[-1]['id'], **bad)), readiness=False)
                self.assertEqual([(p['code'], p['location']) for p in problems],
                                 [('INVALID_OPTION', f'/stages/0/document/nodes/{len(before)}/options/{option}')])

    def test_temporal_filter_binds_every_time_through_an_intermediary(self):
        folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        marker = folder / 'case.foam'
        marker.touch()
        for time in ('0', '1', '2'):
            (folder / time).mkdir()
            (folder / time / 'p').write_text(time)
        document = {'version': 'schemaxis/1', 'time': 1, 'nodes': [
            node('read', 'readOpenFOAM', file=str(marker), cellArrays=['p'], skipZero=False),
            node('intermediary', 'calculator', 'read', expression='p*2', result='twice', association='Cell Data'),
            node('statistics', 'temporalStatistics', 'intermediary')]}
        paths = ParaView().files(document, str(folder))
        self.assertEqual(set(paths.values()), {str(marker), *(str(folder / time / 'p') for time in ('0', '1', '2'))})


@unittest.skipIf(missing(), missing())
class FieldAcceptance(unittest.TestCase):
    def test_required_field_is_checked_before_writing_job_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            warp = node('warp', 'warpScalar', 'data', field=['POINTS', 'sample'],
                        normal=[0, 0, 1], useNormal=True, scale=1)
            data = temporal_input(root / 'series', names=('initial', 'sample'))
            template = workflow(*data, node('sum', 'integrate', 'data'), warp)
            document = template['stages'][0]['document']
            document['time'] = 'latest'
            document['exports'] = [{'id': 'table', 'input': 'warp', 'format': 'csv'}]
            with Session() as session:
                run = session.run(template, base=root, folder=root / 'present')
            self.assertEqual(run['status'], 'complete')
            outputs = run['states'][0]['view']
            self.assertTrue((root / 'present' / outputs['sum']).is_file())
            with (root / 'present' / outputs['table']).open() as handle:
                points = [float(row['Points:2']) for row in csv.DictReader(handle)]
            self.assertEqual((min(points), max(points)), (11, 19))

            warp['options']['field'] = ['POINTS', 'initial']
            rejected = root / 'missing'
            with Session() as session, self.assertRaises(Fault) as failure:
                session.run(template, base=root, folder=rejected)
            self.assertEqual(failure.exception.code, 'JOB_FAILED')
            self.assertIn("warp needs POINTS field 'initial' on the whole input", failure.exception.observed['tail'])
            self.assertEqual(list(rejected.rglob('*.csv')), [])

    def test_each_filter_changes_output_and_matches_fresh_workers(self):
        folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        for operation, (before, options, option, given) in CASES.items():
            with self.subTest(operation=operation):
                if operation == 'temporalStatistics':
                    before = temporal_input(folder / 'samples')
                nodes = before + [node('tested', operation, before[-1]['id'],
                                       **{**options, option: {'$expr': 'setting'}})]
                template = workflow(*nodes, settings={'setting': given[0]})
                document = template['stages'][0]['document']
                document['exports'] = [{'id': 'table', 'input': 'tested', 'format': 'csv',
                                        'association': 'CELLS' if operation in ('cellToPoint', 'pointToCell', 'threshold') else 'POINTS'}]
                if operation == 'cellToPoint':
                    document['exports'].append({'id': 'converted', 'input': 'tested', 'format': 'csv', 'association': 'POINTS'})
                parameters = {'version': 'schemaxis.parameters/1', 'settings': {'setting': values(*given)}}
                together, alone = alone_against_together(self, template, parameters, folder / operation)
                self.assertEqual((together['summary']['run'], together['summary']['starts'], alone), (2, 1, 2))
                tables = list((folder / operation / 'together' / 'outputs' / 'view').glob('table*.csv'))
                self.assertEqual(len(tables), 2)
                self.assertNotEqual(tables[0].read_bytes(), tables[1].read_bytes(), operation)
                if operation == 'cellToPoint':
                    for path in (folder / operation / 'together' / 'outputs' / 'view').glob('converted*.csv'):
                        with path.open() as handle:
                            rows = list(csv.DictReader(handle))
                        self.assertTrue(rows)
                        converted = [float(row['linear']) for row in rows]
                        self.assertEqual((min(converted), max(converted)), (-9.5, 9.5))
                if operation == 'gradient':
                    for path in tables:
                        result = 'first' if 'first' in path.name else 'second'
                        with path.open() as handle:
                            rows = list(csv.DictReader(handle))
                        self.assertTrue(rows)
                        for row in rows:
                            for component, expected in enumerate((1, 2, 3)):
                                self.assertAlmostEqual(float(row[f'{result}:{component}']), expected)
                if operation == 'temporalStatistics':
                    for path in tables:
                        with path.open() as handle:
                            rows = list(csv.DictReader(handle))
                        self.assertEqual([float(row['sample_minimum']) for row in rows], list(range(1, 9)))
                        self.assertEqual([float(row['sample_maximum']) for row in rows], list(range(11, 19)))
                        self.assertEqual('sample_average' in rows[0], 'true' in path.name)
                        if 'true' in path.name:
                            self.assertEqual([float(row['sample_average']) for row in rows], list(range(6, 14)))
                print(f'{operation}: 2 states, starts together=1 alone=2, identical alone/together, distinct option outputs', flush=True)


if __name__ == '__main__':
    unittest.main()
