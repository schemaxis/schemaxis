# Copyright (C) 2026 David L. F. Gaden.
"""Layer 3. Public operation declarations in the generated authoring schemas."""
import json
from pathlib import Path
import unittest
from unittest import mock

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None

from schemaxis_core import check, register, schema
from schemaxis_core.planning import PARAMETERS, WORKFLOW
from schemaxis_adaptors.freecad import FreeCAD
from schemaxis_adaptors.gmsh import Gmsh
from schemaxis_adaptors.paraview import EXPORT_VOCABULARY, ParaView, SCENE_VOCABULARY, VOCABULARY

REFERENCE = Path(__file__).resolve().parents[1] / 'reference'


class Documents(unittest.TestCase):
    def setUp(self):
        registry = mock.patch.dict('schemaxis_core.adaptors._registered', clear=True)
        registry.start()
        self.addCleanup(registry.stop)
        for application in FreeCAD, Gmsh, ParaView:
            register(application())

    def test_every_field_uses_its_declaration(self):
        shape = schema(ParaView.version)
        properties = shape['properties']
        for collection, vocabulary, key in [('nodes', VOCABULARY, 'filter'), ('exports', EXPORT_VOCABULARY, 'format')]:
            branches = properties[collection]['anyOf'][0]['items']['anyOf'][0]['oneOf']
            self.assertEqual([branch['properties'][key]['const'] for branch in branches], list(vocabulary))
            for branch, definition in zip(branches, vocabulary.values()):
                self.assertEqual(branch['description'], definition['meaning'])
                fields = branch['properties']['options']['anyOf'][0] if collection == 'nodes' else branch
                self.check_fields(fields, definition.get('options', {}), shape)
                for port, target in definition.get('inputs', {}).items():
                    field = branch['properties']['inputs']['anyOf'][0]['properties'][port]
                    if isinstance(target, dict):
                        field = field['anyOf'][0]
                        self.assertEqual(field['minItems'], 1)
                        field = field['items']
                    self.assertEqual(field['x-schemaxis-type'], 'node')
        scene = properties['scenes']['anyOf'][0]['items']['anyOf'][0]
        self.check_fields(scene, SCENE_VOCABULARY, shape)
        self.assertEqual(scene['properties']['geometry']['anyOf'][0]['items']['x-schemaxis-type'], 'node')
        for export in properties['exports']['anyOf'][0]['items']['anyOf'][0]['oneOf']:
            self.assertEqual(export['properties']['input']['x-schemaxis-type'], 'node')

    def test_the_slice_origin_is_a_pickable_point_and_the_normal_is_a_direction(self):
        picked = [(name, key, spec['pick']) for name, operation in VOCABULARY.items()
                  for key, spec in operation['options'].items() if 'pick' in spec]
        self.assertEqual(picked, [('slice', 'origin', 'point')])
        branches = schema(ParaView.version)['properties']['nodes']['anyOf'][0]['items']['anyOf'][0]['oneOf']
        cut = next(branch['properties'] for branch in branches if branch['properties']['filter']['const'] == 'slice')
        fields = cut['options']['anyOf'][0]['properties']
        self.assertEqual(fields['origin']['x-schemaxis-pick'], 'point')
        self.assertNotIn('x-schemaxis-pick', fields['normal'])
        self.assertEqual([fields[key]['x-schemaxis-type'] for key in ('origin', 'normal')], ['vector', 'vector'])

    def check_fields(self, container, specs, shape):
        for name, spec in specs.items():
            field = container['properties'][name]
            self.assertEqual(name in container['required'], spec.get('required', False))
            self.assertEqual(field['description'], spec['meaning'])
            self.assertEqual(field['x-schemaxis-type'], spec['type'])
            self.assertEqual(field.get('x-schemaxis-pick'), spec.get('pick'))
            self.assertTrue(shape['$defs'][spec['type']]['description'])
            self.assertEqual(field['anyOf'][1], {'$ref': '#/$defs/marker'})
            if 'choices' in spec:
                self.assertEqual(field['anyOf'][0]['enum'], spec['choices'])
            if 'default' in spec:
                self.assertEqual(field['default'], spec['default'])

    @unittest.skipUnless(Draft202012Validator, 'install jsonschema for independent validation')
    def test_public_examples_and_invalid_documents(self):
        validators = {}
        for version in (WORKFLOW, PARAMETERS, FreeCAD.version, Gmsh.version, ParaView.version):
            shape = schema(version)
            Draft202012Validator.check_schema(shape)
            validators[version] = Draft202012Validator(shape)
        for case in ('r2', 'r3'):
            template = json.loads((REFERENCE / case / 'template.json').read_text())
            parameters = json.loads((REFERENCE / case / 'parameters.json').read_text())
            validators[WORKFLOW].validate(template)
            validators[PARAMETERS].validate(parameters)
            for stage in template['stages']:
                document = stage['document']
                validators[document['version']].validate(document)
        template['definitions']['visible'] = ['cut']
        document['scenes'][0]['geometry'] = {'$document': '/definitions/visible'}
        node = document['nodes'][1]
        template['definitions']['shared'] = node['options']
        node['options'] = {'$document': '/definitions/shared'}
        node['inputs'] = {'$document': '/definitions/ports'}
        template['definitions']['ports'] = {'input': 'case'}
        node['filter'] = {'$expr': "'slice'"}
        for time in ({'latest': {'$expr': 'time'}}, {'indices': [{'$expr': 'position'}]},
                     {'indexRange': [0, {'$expr': 'time'}]}, {'values': {'$document': '/definitions/direction'}}):
            document['time'] = time
            self.assertEqual(check(template, readiness=False), [])
            validators[WORKFLOW].validate(template)
            validators[ParaView.version].validate(document)
        view = validators[ParaView.version]
        document = {'version': ParaView.version, 'nodes': [{'id': 'a', 'filter': 'wavelet'}]}
        cut = {'id': 'cut', 'filter': 'slice', 'inputs': {'input': 'a'},
               'options': {'origin': [0, {'$expr': 'n'}, 0], 'normal': {'$document': '/settings/up'}}}
        document['nodes'].append(cut)
        for time in ('all', 'first', 'latest', 0.5, {'latest': 2}, {'first': 3}, {'values': [0.1, 1]},
                     {'valueRange': [0, 0.5]}, {'indices': [2]}, {'indexRange': [2, 3]}):
            view.validate({**document, 'time': time})
        self.assertFalse(view.is_valid({**document, 'time': {'indexRange': [2]}}))
        for invalid in ({'inputs': {'input': ['a']}}, {'options': {}}, {'filter': 'absent'},
                        {'options': {'origin': [0, 1], 'normal': [1, 0, 0]}}):
            document['nodes'][1] = {**cut, **invalid}
            self.assertFalse(view.is_valid(document))
        document['nodes'][1] = cut
        document['scenes'] = [{'id': 'picture', 'geometry': ['cut'], 'legend': True}]
        self.assertFalse(view.is_valid(document))
        document['scenes'][0]['colour'] = ['POINTS', 'number']
        document['exports'] = [{'id': 'table', 'input': 'cut', 'format': 'csv', 'association': 'CELLS'}]
        view.validate(document)
        document['exports'][0]['format'] = 'vtu'
        self.assertFalse(view.is_valid(document))
