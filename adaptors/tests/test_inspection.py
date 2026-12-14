# Copyright (C) 2026 David L. F. Gaden.
"""Reading case declarations without locating or starting the application."""
import copy
import gzip
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from schemaxis_core import Fault, LiveData, register
from schemaxis_adaptors.paraview import ParaView
from schemaxis_adaptors.paraview.headers import declaration

register(ParaView())


def field(folder, name='U', kind='volVectorField', compressed=False):
    folder.mkdir(parents=True, exist_ok=True)
    header = ('/* FoamFile { class wrong; object fake; } */\nFoamFile\n{\n'
              'format binary; arch "LSB;label=32;scalar=64"; // object fake;\n'
              f'class {kind}; object {name};\n}}\n').encode() + b'\xff' * 10000
    (folder / (name + '.gz' if compressed else name)).write_bytes(gzip.compress(header) if compressed else header)


class Inspect(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'case.foam').touch()
        self.options = {'file': {'$expr': 'source'}}
        self.document = {'version': ParaView.version, 'nodes': [
            {'id': 'reader', 'filter': 'readOpenFOAM', 'options': self.options}]}
        self.template = {'version': 'schemaxis.workflow/2', 'definitions': {'source': 'case.foam'},
                         'stages': [{'id': 'view', 'document': self.document}]}
        self.live = LiveData()
        self.addCleanup(self.live.release)
        for patch in (mock.patch('subprocess.Popen'), mock.patch.object(ParaView, 'locate'),
                      mock.patch.object(ParaView, 'files')):
            patch.start().side_effect = AssertionError('inspection tried to load the application or its inputs')
            self.addCleanup(patch.stop)

    def inspect(self, **options):
        return self.live.inspect(self.template, 'view', 'reader', base=self.root, **options)

    def test_only_the_requested_sample_and_reader_are_inspected(self):
        field(self.root / '0')
        field(self.root / '0.60', 'p', 'volScalarField', True)
        field(self.root / '1')
        self.document['nodes'].append({'id': 'later', 'filter': {'$expr': 'unfinished'}})
        self.document['time'] = {'$expr': 'also_unfinished'}
        self.options['cellArrays'] = {'$expr': 'unknown'}
        before = copy.deepcopy(self.template)
        with mock.patch('schemaxis_adaptors.paraview.headers.declaration', wraps=declaration) as read:
            self.live.nodes(self.template, 'view')
            read.assert_not_called()
            result = self.inspect()
            read.assert_called_once_with(str(self.root / '1' / 'U'))
        self.assertEqual((result['times'], result['time'], result['coverage']), ([0.6, 1], 1, 'complete'))
        worker = mock.Mock(memory=123)
        with mock.patch.object(self.live, '_worker', worker):
            self.assertEqual(self.inspect(time=0.6)['fields'], [{'name': 'p', 'class': 'volScalarField'}])
            self.assertEqual(self.live.memory_bytes, 123)
            self.assertEqual(worker.method_calls, [])
        self.assertEqual(self.template, before)
        self.assertEqual(self.live.memory_bytes, 0)
        self.options['skipZero'] = False
        self.assertEqual(self.inspect(time=0)['times'], [0, 0.6, 1])
        with self.assertRaisesRegex(Fault, 'TIMES_NOT_STORED'):
            self.inspect(time=0.7)

    def test_partitions_must_agree_at_the_selected_time(self):
        for part in ('processor0', 'processor1'):
            field(self.root / part / '1')
            field(self.root / part / '1', 'p', 'volScalarField', True)
        field(self.root / 'processorSaved' / '99')
        field(self.root / 'processor1' / '2')
        partial = self.inspect()
        self.assertEqual((partial['partitions'], partial['times'], partial['fields']), (2, [1, 2], []))
        self.assertEqual(partial['coverage'], 'partial')
        self.assertEqual(len(self.inspect(time=1)['fields']), 2)
        field(self.root / 'processor0' / '1', kind='volScalarField')
        changed = self.inspect(time=1)
        self.assertEqual(changed['coverage'], 'partial')
        self.assertEqual(changed['fields'], [{'name': 'p', 'class': 'volScalarField'}])
        self.options['caseType'] = 'Reconstructed Case'
        empty = self.inspect()
        self.assertEqual((empty['coverage'], empty['time'], empty['times']), ('unavailable', None, []))

    def test_a_plain_and_compressed_sibling_conflict_even_when_one_is_a_dictionary(self):
        first, second = self.root / 'processor0' / '1', self.root / 'processor1' / '1'
        for part in (first, second):
            field(part, 'p', 'volScalarField')
        field(second)
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                field(first, kind='dictionary', compressed=compressed)
                field(first, compressed=not compressed)
                result = self.inspect()
                self.assertEqual(result['coverage'], 'partial')
                self.assertTrue(result['warnings'])
                self.assertEqual(result['fields'], [{'name': 'p', 'class': 'volScalarField'}])

    def test_malformed_duplicate_keys_are_rejected_but_quoted_decoys_are_ignored(self):
        folder = self.root / '1'
        field(folder, 'p', 'volScalarField')
        header = 'FoamFile {note "class wrong; object fake;"; class volVectorField; object U;'
        (folder / 'U').write_text(header + ' /* class other; */ }')
        self.assertEqual(self.inspect()['coverage'], 'complete')
        for invalid in ('class "volScalarField";', 'object "U";', 'class ;', 'object U other;', 'class'):
            with self.subTest(invalid=invalid):
                (folder / 'U').write_text(header + invalid + '}')
                result = self.inspect()
                self.assertEqual(result['coverage'], 'partial')
                self.assertTrue(result['warnings'])
                self.assertEqual(result['fields'], [{'name': 'p', 'class': 'volScalarField'}])

    def test_malformed_headers_are_bounded_and_special_files_are_never_read(self):
        folder = self.root / '1'
        field(folder)
        os.mkfifo(folder / 'pipe')
        (folder / 'link').symlink_to(folder / 'U')
        (self.root / '3').symlink_to(folder)
        (folder / 'long').write_bytes(b' ' * 4096 + b'FoamFile {class volScalarField;object long;}')
        (folder / 'broken.gz').write_bytes(b'\x1f\x8b')
        (folder / 'repeated').write_text('FoamFile {class volScalarField;object repeated;object other;}')
        (folder / 'directive').write_text('FoamFile {class volScalarField;object directive;#include "x"}')
        (folder / 'path').write_text('FoamFile {class volScalarField;object ../U;}')
        result = self.inspect()
        self.assertEqual(result['fields'], [{'name': 'U', 'class': 'volVectorField'}])
        self.assertEqual((result['times'], result['coverage'], len(result['warnings'])), ([1], 'partial', 1))
        field(folder, compressed=True)
        self.assertEqual(self.inspect()['fields'], [])
        (self.root / 'processor0').symlink_to(folder)
        with self.assertRaisesRegex(Fault, 'LIVE_DATA_UNSUPPORTED'):
            self.inspect()

    def test_a_state_resolves_the_file_but_a_prior_stage_is_never_run(self):
        field(self.root / '1')
        parameters = {'version': 'schemaxis.parameters/1', 'definitions': {
            'source': {'$analytic': {'type': 'values', 'values': ['absent.foam', 'case.foam']}}}}
        with self.assertRaisesRegex(Fault, 'LIVE_DATA_PENDING') as pending:
            self.inspect(parameters=parameters)
        self.assertEqual(pending.exception.location, '/stages/0/document/nodes/0/options/file')
        with self.assertRaisesRegex(Fault, 'INPUT_MISSING'):
            self.inspect(parameters=parameters, state=0)
        self.assertEqual(self.inspect(parameters=parameters, state=1)['coverage'], 'complete')
        self.template['stages'].insert(0, {'id': 'before', 'document': {'version': 'schemaxis.command/1',
                                          'command': ['false'], 'outputs': {'case': {'path': 'case', 'type': 'text'}}}})
        self.options['file'] = {'$artifact': 'before', 'name': 'case'}
        with self.assertRaisesRegex(Fault, 'LIVE_DATA_PENDING') as pending:
            self.inspect()
        self.assertEqual(pending.exception.location, '/stages/1/document/nodes/0/options/file')
        self.document['nodes'][0]['filter'] = 'wavelet'
        with self.assertRaisesRegex(Fault, 'LIVE_DATA_UNSUPPORTED'):
            self.inspect()
