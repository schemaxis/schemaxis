# Copyright (C) 2026 David L. F. Gaden.
"""Host-only authoring declarations remain separate from runtime schemas."""
import unittest
from unittest.mock import patch
from schemaxis.studio_catalogue import catalogue, validate_authoring, validate_authoring_schema
from schemaxis.studio_guidance import validate_record
from schemaxis.core.faults import SchemaxisError


class ElementAuthoring(unittest.TestCase):
    def test_reference_declaration_projects_without_native_processes(self):
        with patch('subprocess.Popen', side_effect=AssertionError('host only')):
            items = catalogue('paraview')['items']
        item = next(item for item in items if item.get('operation') == 'extractBlock')
        self.assertEqual(item['authoring']['naming']['path'], '/options/selectors')
        self.assertEqual(item['authoring']['multiMode']['grouping'], 'exact-list')
        self.assertNotIn('authoring', item['schema'].get('properties', {}))
        self.assertFalse(any('authoring' in item for item in items if item.get('operation') != 'extractBlock'))

    def test_invalid_policies_are_refused(self):
        for policy in ({'unknown': {}}, {'naming': {'path': '/id', 'style': 'literal'}},
                       {'multiMode': {'path': '/options/selectors', 'grouping': 'magic'}}):
            with self.subTest(policy=policy), self.assertRaises(ValueError):
                validate_authoring(policy)
        validate_record({'status': 'reviewed', 'explanation': 'Useful description.',
                         'authoring': {'naming': {'path': '/options/field', 'style': 'literal'}}})

    def test_schema_policy_paths_are_checked_before_rendering(self):
        item = {'id': 'operation:example', 'at': '/nodes/-',
                'schema': {'properties': {'id': {'type': 'string'}, 'options': {'$ref': '#/$defs/options'}}},
                'authoring': {'multiMode': {'path': '/options/missing'}}}
        definitions = {'options': {'type': 'object', 'properties': {'items': {'anyOf': [
            {'type': 'array', 'items': {'anyOf': [{'type': 'string'}, {'type': 'object'}]}},
            {'type': 'object'}]}, 'number': {'type': 'number'}}}}
        for path in ('/options/missing', '/options/number'):
            item['authoring']['multiMode']['path'] = path
            with self.assertRaises(SchemaxisError) as caught:
                validate_authoring_schema(item, definitions)
            self.assertEqual(caught.exception.fault.code, 'INVALID_STUDIO_GUIDANCE')
        item['authoring']['multiMode']['path'] = '/options/items'
        validate_authoring_schema(item, definitions)
