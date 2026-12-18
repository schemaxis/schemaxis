# Copyright (C) 2026 David L. F. Gaden.
"""Layer 3, design 5.3. Check the declarations supplied by every installed adaptor."""
import json
import unittest
from unittest import mock

from schemaxis_core import Adaptor, installed, operations, register


class Example(Adaptor):
    version = 'example/1'
    definition = {'native': 'Rotate', 'meaning': 'Turn an object.', 'search': ['spin'],
                  'options': {'angle': {'type': 'number', 'meaning': 'Turn in degrees.', 'required': True,
                                        'search': ['inclination']}}}

    def operations(self):
        return [{'adaptor': 'example', 'name': 'turn', 'kind': 'action', 'definition': self.definition,
                 'collection': 'steps', 'fragment': {'action': 'turn', 'options': {'angle': '<number>'}}}]


class Declarations(unittest.TestCase):
    def text(self, value):
        self.assertIsInstance(value, str)
        self.assertTrue(value.strip())

    def guidance(self, definition):
        for key in ('units', 'link'):
            if key in definition:
                self.text(definition[key])
        for key in ('mistakes', 'search'):
            self.assertIsInstance(definition.get(key, []), list)
            for term in definition.get(key, []):
                self.text(term)

    def option(self, spec):
        self.text(spec['meaning'])
        self.text(spec['type'])
        self.guidance(spec)
        self.assertIsInstance(spec.get('required', False), bool)
        if 'sets' in spec:
            self.text(spec['sets'])
        if spec['type'] == 'choice':
            self.assertIsInstance(spec['choices'], list)
            self.assertTrue(spec['choices'])
            for entry in spec['choices']:
                self.text(entry)
            if 'default' in spec:
                self.assertIn(spec['default'], spec['choices'])

    def test_installed_declarations(self):
        with mock.patch.dict('schemaxis_core.adaptors._registered'):
            register(Example())
            rows = operations()
        self.assertIn(Example.version, [row['documentVersion'] for row in rows])
        seen = set()
        for row in rows:
            identity = tuple(row[key] for key in ('documentVersion', 'adaptor', 'kind', 'name'))
            with self.subTest(identity=identity):
                for value in (*identity, row['collection']):
                    self.text(value)
                self.assertNotIn(identity, seen)
                seen.add(identity)
                self.assertEqual(json.loads(json.dumps(row, allow_nan=False)), row)
                self.assertIsInstance(row['fragment'], dict)
                self.assertTrue(row['fragment'])
                definition = row['definition']
                self.text(definition['meaning'])
                self.assertIn('search', definition)
                self.guidance(definition)
                if 'type' in definition:
                    self.option(definition)
                elif 'native' in definition or 'output' not in definition:
                    self.text(definition['native'])
                    self.assertIsInstance(definition['options'], dict)
                for name, spec in definition.get('options', {}).items():
                    self.text(name)
                    self.option(spec)
                for port, target in definition.get('inputs', {}).items():
                    self.text(port)
                    self.text(target['sets'] if isinstance(target, dict) else target)
                for effect in ('changes', 'adds', 'removes'):
                    self.assertIsInstance(definition.get(effect, []), list)
                    for path in definition.get(effect, []):
                        self.text(path)

    @mock.patch('schemaxis_core.adaptors.metadata.entry_points')
    def test_manifest_packages_do_not_shadow_adaptor_classes(self, entries):
        package = mock.Mock(value='example_manifest')
        scheduler = mock.Mock(value='example:Example')
        scheduler.load.return_value = Example
        entries.return_value = [package, scheduler]
        self.assertIsInstance(installed()[Example.version], Example)
        package.load.assert_not_called()

    @mock.patch('schemaxis_core.adaptors.metadata.entry_points', return_value=[])
    @mock.patch.dict('schemaxis_core.adaptors._registered', clear=True)
    def test_discovery_without_native_applications(self, entries):
        self.assertEqual(operations(), [])
        legacy = mock.Mock(spec=['version'], version='legacy/1')
        register(legacy)
        register(Example())
        self.assertIs(installed()[legacy.version], legacy)
        row, = operations('SPIN turn', adaptor='example', kind='action', document_version=Example.version)
        self.assertEqual(row, {**Example().operations()[0], 'documentVersion': Example.version})
        row['definition']['options']['angle'].clear()
        self.assertEqual(operations('rotate degrees')[0]['definition']['options']['angle']['type'], 'number')
        for wrong in ({'adaptor': 'other'}, {'kind': 'other'}, {'document_version': 'example/2'}):
            self.assertEqual(operations(**wrong), [])
        self.assertEqual(operations('turn inclination')[0]['name'], 'turn')
        self.assertEqual(operations('turn nowhere'), [])
