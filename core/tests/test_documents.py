# Copyright (C) 2026 David L. F. Gaden.
"""Workflow document loading with and without the optional YAML dependency."""
from importlib.util import find_spec
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from schemaxis_core import Fault
from schemaxis_core.documents import load_document


class DocumentFiles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name, source):
        """Write a fixture in the test's disposable directory."""
        path = self.folder / name
        path.write_text(source, encoding='utf-8')
        return path

    def fault(self, path, code):
        """Check the fault category and its source path."""
        with self.assertRaises(Fault) as raised:
            load_document(path)
        self.assertEqual(raised.exception.code, code)
        self.assertEqual(raised.exception.observed['path'], str(path))
        return raised.exception


class Documents(DocumentFiles):
    def test_json_is_the_default_without_yaml(self):
        path = self.write('workflow.schemaxis', '{"title": "café", "data": [null, 1, 2.0, true, "on"]}')
        with mock.patch.dict(sys.modules, {'yaml': None}):
            document = load_document(str(path))
        self.assertEqual(document, {'title': 'café', 'data': [None, 1, 2.0, True, 'on']})

    def test_missing_yaml_dependency_has_a_recovery_message(self):
        path = self.write('workflow.yaml', 'version: schemaxis.workflow/2\n')
        with mock.patch.dict(sys.modules, {'yaml': None}):
            fault = self.fault(path, 'YAML_UNAVAILABLE')
        self.assertIn('schemaxis-core[yaml]', fault.message)

    def test_unreadable_and_non_utf8_files(self):
        self.fault(self.folder / 'missing.json', 'DOCUMENT_READ_FAILED')
        path = self.folder / 'template.json'
        path.write_bytes(b'\xff')
        self.fault(path, 'DOCUMENT_ENCODING')

    def test_invalid_json_has_line_and_column(self):
        fault = self.fault(self.write('template.json', '{\n "bad":\n}'), 'INVALID_JSON')
        self.assertEqual((fault.observed['line'], fault.observed['column']), (3, 1))


@unittest.skipUnless(find_spec('yaml'), 'install schemaxis-core[yaml] to test YAML parsing')
class YAMLDocuments(DocumentFiles):
    def test_workflow_and_parameter_files_yield_the_same_data_as_json(self):
        cases = {
            'template.yaml': (
                '''version: schemaxis.workflow/2
stages:
  - id: echo
    document:
      version: schemaxis.command/1
      command: [echo, 'café', '123']
''',
                {'version': 'schemaxis.workflow/2', 'stages': [{'id': 'echo', 'document': {
                    'version': 'schemaxis.command/1', 'command': ['echo', 'café', '123']}}]}),
            'parameters.YML': (
                '''%YAML 1.2
---
version: schemaxis.parameters/1
settings: {mode: on, yes: false, scale: 1e2, step: 08, colour: 0xF, mask: 0o10,
           when: '2026-12-13', note: null, '<<': "keep this key"}
''',
                {'version': 'schemaxis.parameters/1', 'settings': {
                    'mode': 'on', 'yes': False, 'scale': 100.0, 'step': 8, 'colour': 15, 'mask': 8,
                    'when': '2026-12-13', 'note': None, '<<': 'keep this key'}}),
        }
        for name, (source, expected) in cases.items():
            with self.subTest(name=name):
                document = load_document(self.write(name, source))
                baseline = load_document(self.write('baseline.json', json.dumps(expected)))
                self.assertEqual(json.dumps(document, allow_nan=False, sort_keys=True),
                                 json.dumps(baseline, sort_keys=True))

    def test_rejects_yaml_constructs_without_a_json_equivalent(self):
        cases = (
            ('settings:\n  rate: 1\n  "rate": 2\n', 'DUPLICATE_KEY', 3, 3),
            ('? [one, two]\n: value\n', 'INVALID_YAML_KEY', 1, 3),
            ('1: text\n', 'INVALID_YAML_KEY', 1, 1),
            ('<<: {rate: 1}\n', 'INVALID_YAML_KEY', 1, 1),
            ('date: 2026-12-13\n', 'INVALID_YAML_VALUE', 1, 7),
            ('rate: .inf\n', 'INVALID_YAML_VALUE', 1, 7),
            ('rate: 1e9999\n', 'INVALID_YAML_VALUE', 1, 7),
            ('value: !!python/tuple [1, 2]\n', 'UNSUPPORTED_YAML', 1, 8),
            ('value: !!binary YQ==\n', 'UNSUPPORTED_YAML', 1, 8),
            ('value: &root [*root]\n', 'UNSUPPORTED_YAML', 1, 8),
            ('value: *other\n', 'UNSUPPORTED_YAML', 1, 8),
            ('%YAML 1.1\n---\nvalue: on\n', 'UNSUPPORTED_YAML', 1, 1),
            ('one: [a\n', 'INVALID_YAML', 2, 1),
            ('one: 1\n---\ntwo: 2\n', 'INVALID_YAML', 2, 1),
        )
        for source, code, line, column in cases:
            with self.subTest(source=source):
                fault = self.fault(self.write('invalid.yaml', source), code)
                self.assertEqual((fault.observed['line'], fault.observed['column']), (line, column))

    def test_bounds_nested_and_wide_yaml(self):
        depth = 256
        fault = self.fault(self.write('deep.yaml', '[' * depth + '0' + ']' * depth), 'DOCUMENT_LIMIT')
        self.assertEqual(fault.observed['line'], 1)
        with mock.patch('schemaxis_core.documents._YAML_NODES', 4):
            fault = self.fault(self.write('wide.yaml', '[1, 2, 3, 4]'), 'DOCUMENT_LIMIT')
        self.assertEqual(fault.observed['column'], 11)
