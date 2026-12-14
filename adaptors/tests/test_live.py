# Copyright (C) 2026 David L. F. Gaden.
"""Explicit node bounds, with real reader reuse and no job outputs."""
import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from schemaxis_core import Fault, LiveData, Session
from test_paraview import CUT, missing, values, workflow
from test_paraview_fields import temporal_input
from test_paraview_topology import grid

SWEPT = {'version': 'schemaxis.parameters/1', 'settings': {'position': values(-6, -1, 3)}}


def tetrahedron(path, scale):
    grid(path, [(0, 0, 0), (scale, 0, 0), (0, scale, 0), (0, 0, scale)], [(0, 1, 2, 3)], 10)


def pipeline():
    template = workflow({'id': 'reader', 'filter': 'readUnstructuredGrid', 'options': {'files': ['mesh.vtu']}},
                        {'id': 'skin', 'filter': 'surface', 'inputs': {'input': 'reader'}},
                        {'id': 'sum', 'filter': 'integrate', 'inputs': {'input': 'skin'}},
                        scenes=[{'id': 'picture', 'geometry': ['reader']}])
    template['stages'][0]['document']['exports'] = [{'id': 'table', 'format': 'csv', 'input': 'skin'}]
    return template


class LiveBounds(unittest.TestCase):
    def test_inspection_and_pending_requests_do_not_start_an_application(self):
        template = pipeline()
        document = template['stages'][0]['document']
        with LiveData() as live, mock.patch('subprocess.Popen', side_effect=AssertionError('application started')):
            self.assertEqual(live.nodes(template, 'view'), ['reader', 'skin', 'sum'])
            with self.assertRaisesRegex(Fault, 'INVALID_NODE'):
                live.bounds(template, 'view', 'gone')
            with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(Fault, 'INPUT_MISSING'):
                live.bounds(template, 'view', 'skin', base=folder)
            with self.assertRaisesRegex(Fault, 'LIVE_DATA_PENDING'):
                live.bounds(CUT, 'view', 'cut', parameters=SWEPT)
            with self.assertRaisesRegex(Fault, 'INVALID_STATE'):
                live.bounds(CUT, 'view', 'cut', parameters=SWEPT, state=3)
            document['time'] = 'all'
            with self.assertRaisesRegex(Fault, 'LIVE_DATA_PENDING'):
                live.bounds(template, 'view', 'skin')
            document.pop('time')
            template['stages'].insert(0, {'id': 'before', 'document': {
                'version': 'schemaxis.command/1', 'command': ['false'],
                'outputs': {'mesh': {'path': 'mesh.vtu', 'type': {'meaning': 'mesh', 'encoding': 'vtu'}}}}})
            document['nodes'][0]['options']['files'] = [{'$artifact': 'before', 'name': 'mesh'}]
            with self.assertRaisesRegex(Fault, 'LIVE_DATA_PENDING'):
                live.bounds(template, 'view', 'skin')
            self.assertEqual(live.memory_bytes, 0)

    @unittest.skipIf(missing(), missing())
    def test_refresh_content_and_release(self):
        template = pipeline()
        document = template['stages'][0]['document']
        document['nodes'].insert(1, {'id': 'unfinished', 'filter': {'$expr': 'missing'}})
        document['scenes'][0]['geometry'] = [{'$expr': 'missing'}]
        original = copy.deepcopy(template)
        with tempfile.TemporaryDirectory() as folder, LiveData() as live:
            path = Path(folder, 'mesh.vtu')
            tetrahedron(path, 1)
            first = live.bounds(template, 'view', 'skin', base=folder)
            self.assertEqual(first['bounds'], {'min': [0] * 3, 'max': [1] * 3})
            self.assertEqual(first['made'], ['reader', 'skin'])
            self.assertGreater(first['memoryBytes'], 0)
            self.assertEqual(first['memoryBytes'], live.memory_bytes)
            process = live._worker.process
            again = live.bounds(template, 'view', 'skin', base=folder)
            self.assertEqual(again['made'], [])
            self.assertEqual(again['bounds'], first['bounds'])
            with self.assertRaisesRegex(Fault, 'INVALID_NODE'):
                live.bounds(template, 'view', 'gone', base=folder)
            self.assertEqual(live.bounds(template, 'view', 'sum', base=folder)['made'], ['sum'])
            old = path.stat()
            tetrahedron(path, 2)
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            self.assertEqual(path.stat().st_size, old.st_size)
            refreshed = live.bounds(template, 'view', 'skin', base=folder)
            self.assertEqual(refreshed['bounds'], {'min': [0] * 3, 'max': [2] * 3})
            self.assertEqual(refreshed['made'], ['reader', 'skin'])
            self.assertIs(live._worker.process, process)
            self.assertIsNone(process.poll())
            live.release()
            live.release()
            self.assertEqual(live.memory_bytes, 0)
            self.assertEqual(process.poll(), 0)
            fresh = live.bounds(template, 'view', 'skin', base=folder)
            self.assertEqual(fresh['bounds'], refreshed['bounds'])
            self.assertEqual(fresh['made'], ['reader', 'skin'])
            restarted = live._worker.process
            self.assertIsNot(restarted, process)
            self.assertEqual(template, original)
            self.assertEqual(list(Path(folder).iterdir()), [path])
        self.assertEqual(restarted.poll(), 0)

    @unittest.skipIf(missing(), missing())
    def test_selected_state_and_run_are_independent(self):
        with tempfile.TemporaryDirectory() as folder, LiveData() as live:
            for state, position in ((0, -6), (2, 3), (1, -1)):
                reply = live.bounds(CUT, 'view', 'cut', parameters=SWEPT, state=state, base=folder)
                self.assertEqual(reply['stage'], 'view')
                self.assertEqual(reply['node'], 'cut')
                self.assertEqual(reply['state'], state)
                self.assertEqual(reply['time'], 0)
                self.assertEqual(reply['bounds']['min'][0], position)
                self.assertEqual(reply['bounds']['max'][0], position)
            self.assertEqual(list(Path(folder).iterdir()), [])
            with Session() as session:
                template = workflow({'id': 'data', 'filter': 'wavelet'},
                                    {'id': 'sum', 'filter': 'integrate', 'inputs': {'input': 'data'}})
                record = session.run(template, folder=os.path.join(folder, 'run'))
                self.assertEqual(record['status'], 'complete')
            again = live.bounds(CUT, 'view', 'cut', parameters=SWEPT, state=1, base=folder)
            self.assertEqual(again['bounds'], reply['bounds'])
            self.assertEqual(again['made'], [])

    @unittest.skipIf(missing(), missing())
    def test_time_and_missing_field(self):
        with tempfile.TemporaryDirectory() as folder, LiveData() as live:
            root = Path(folder)
            template = workflow(*temporal_input(root / 'series'),
                                {'id': 'warp', 'filter': 'warpScalar', 'inputs': {'input': 'data'},
                                 'options': {'field': ['POINTS', 'sample'], 'normal': [0, 0, 1],
                                             'useNormal': True, 'scale': 1}})
            for selection, time in [('first', 0), ('latest', 1), (0, 0)]:
                template['stages'][0]['document']['time'] = selection
                reply = live.bounds(template, 'view', 'warp', base=folder)
                self.assertEqual(reply['time'], time)
                self.assertEqual(reply['bounds']['min'], [0, 0, 1 + 10 * time])
                self.assertEqual(reply['bounds']['max'], [1, 1, 9 + 10 * time])
            document = template['stages'][0]['document']
            document['time'] = 0.25
            self.assertEqual(live.bounds(template, 'view', 'warp', base=folder)['time'], 0.25)
            document['nodes'][1]['options']['field'][1] = 'missing'
            with self.assertRaisesRegex(Fault, "needs POINTS field 'missing'"):
                live.bounds(template, 'view', 'warp', base=folder)
            self.assertEqual(live.memory_bytes, 0)

    @unittest.skipIf(missing(), missing())
    def test_partial_composite_is_never_reported_as_complete(self):
        with tempfile.TemporaryDirectory() as folder, LiveData() as live:
            root = Path(folder)
            template = workflow({'id': 'blocks', 'filter': 'readMultiBlock', 'options': {'files': ['blocks.vtm']}},
                                {'id': 'skin', 'filter': 'surface', 'inputs': {'input': 'blocks'}})
            (root / 'blocks.vtm').write_text('<VTKFile type="vtkMultiBlockDataSet" version="1.0">'
                                             '<vtkMultiBlockDataSet><DataSet index="0" file="mesh.vtu"/>'
                                             '<DataSet index="1" file="other.vtu"/></vtkMultiBlockDataSet></VTKFile>')
            tetrahedron(root / 'mesh.vtu', 2)
            other = root / 'other.vtu'
            for scale in (7, 6):
                tetrahedron(other, scale)
                reply = live.bounds(template, 'view', 'skin', base=folder)
                self.assertEqual(reply['made'], ['blocks', 'skin'])
                self.assertEqual(reply['bounds']['max'], [scale] * 3)
            other.write_text('not a mesh')
            process = live._worker.process
            for _ in range(2):
                with self.assertRaisesRegex(Fault, 'incomplete pipeline data'):
                    live.bounds(template, 'view', 'skin', base=folder)
                self.assertEqual(live.memory_bytes, 0)
            self.assertEqual(process.poll(), 0)
            tetrahedron(other, 4)
            self.assertEqual(live.bounds(template, 'view', 'skin', base=folder)['bounds']['max'], [4] * 3)
            other.unlink()
            with self.assertRaisesRegex(Fault, 'INPUT_MISSING'):
                live.bounds(template, 'view', 'skin', base=folder)
