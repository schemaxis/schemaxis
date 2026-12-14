# Copyright (C) 2026 David L. F. Gaden.
"""Layer 3, design 5.3. Authoring schemas, with an optional independent validator."""
import json
from pathlib import Path
import unittest
from unittest import mock

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None

from schemaxis_core import Adaptor, Fault, check, register, schema
from schemaxis_core.command import Command
from schemaxis_core.planning import PARAMETERS, WORKFLOW
from schemaxis_core.schemas import array, record, variants

R1 = Path(__file__).resolve().parents[1] / 'reference' / 'r1'


class Example(Adaptor):
    version = 'example/1'
    definition = {'native': 'Rotate', 'meaning': 'Turn an object.', 'search': ['spin'],
                  'options': {'angle': {'type': 'number', 'meaning': 'Degrees.', 'required': True},
                              'axis': {'type': 'choice', 'meaning': 'Direction.', 'choices': ['X', 'Y'],
                                       'default': 'X'},
                              'extra': {'type': 'unfamiliar', 'meaning': 'Application-specific detail.'}}}

    def skeleton(self):
        return record({'actions': array(variants({'turn': self.definition}, 'do'), 1)}, ['actions'], title='Example')

    def locate(self, document):
        raise AssertionError('readiness requested')


class Unavailable(Adaptor):
    version = 'legacy/1'


class Schemas(unittest.TestCase):
    def setUp(self):
        registry = mock.patch.dict('schemaxis_core.adaptors._registered', clear=True)
        registry.start()
        self.addCleanup(registry.stop)
        register(Example())
        register(Unavailable())

    def test_execution_schema_distinguishes_worker_counts_from_resource_amounts(self):
        limits = schema(WORKFLOW)['properties']['execution']['properties']
        self.assertEqual(limits['maxWorkers'], {'type': 'integer', 'minimum': 1})
        for name in ('cpus', 'memoryMB'):
            self.assertEqual(limits[name], {'type': 'number', 'exclusiveMinimum': 0})

    def test_skeleton_cannot_replace_shared_definitions(self):
        for keyword in ('$defs', '$schema', '$id'):
            shape = record({}, **{keyword: {}})
            with mock.patch.object(Example, 'skeleton', return_value=shape):
                for version in (Example.version, WORKFLOW):
                    with self.assertRaises(Fault) as raised:
                        schema(version)
                    self.assertEqual(raised.exception.code, 'INVALID_SKELETON')
                    self.assertEqual(raised.exception.observed['reserved'], [keyword])

    def test_adaptor_skeleton(self):
        self.assertIsNone(schema(Unavailable.version))
        self.assertIsNone(schema('not-installed/1'))
        with mock.patch('subprocess.Popen', side_effect=AssertionError('process started')):
            shape = schema(Example.version)
        self.assertEqual(shape['title'], 'Example')
        branch, = shape['properties']['actions']['anyOf'][0]['items']['anyOf'][0]['oneOf']
        self.assertEqual(branch['description'], Example.definition['meaning'])
        self.assertEqual(branch['properties']['do'], {'const': 'turn'})
        self.assertIn('options', branch['required'])
        settings = branch['properties']['options']['anyOf'][0]
        self.assertEqual(settings['required'], ['angle'])
        extra = settings['properties']['extra']
        self.assertEqual(extra['x-schemaxis-type'], 'unfamiliar')
        self.assertEqual(extra['anyOf'][0], {'$ref': '#/$defs/variable'})
        axis = settings['properties']['axis']
        self.assertEqual((axis['x-schemaxis-type'], axis['description'], axis['default']),
                         ('choice', 'Direction.', 'X'))
        axis['anyOf'][0]['enum'].append('Z')
        self.assertEqual(Example.definition['options']['axis']['choices'], ['X', 'Y'])
        self.assertNotEqual(shape, schema(Example.version))

    @unittest.skipUnless(Draft202012Validator, 'install jsonschema for independent validation')
    def test_examples_and_rejections(self):
        validators = {}
        for version in (WORKFLOW, PARAMETERS, Command.version, Example.version):
            shape = json.loads(json.dumps(schema(version), allow_nan=False))
            Draft202012Validator.check_schema(shape)
            validators[version] = Draft202012Validator(shape)
        template = json.loads((R1 / 'template.json').read_text())
        validators[WORKFLOW].validate(template)
        validators[PARAMETERS].validate(json.loads((R1 / 'parameters.json').read_text()))
        for stage in template['stages']:
            validators[Command.version].validate(stage['document'])
        first = template['stages'][0]['document']
        first['command'] = {'$document': '/definitions/argv'}
        template['definitions'] = {'argv': ['printf', 'hello']}
        self.assertEqual(check(template, readiness=False), [])
        validators[WORKFLOW].validate(template)
        validators[Command.version].validate(first)
        document = {'version': Example.version, 'actions': [{'do': 'turn', 'options': {'angle': {'$expr': 'n'}}}]}
        template['stages'][0]['document'] = document
        for extra in ('plain text', {'custom': [1, 2, 3]}):
            document['actions'][0]['options']['extra'] = extra
            validators[Example.version].validate(document)
            validators[WORKFLOW].validate(template)
        document['actions'][0]['options'] = {'axis': 'X'}
        self.assertFalse(validators[WORKFLOW].is_valid(template))
        template['stages'][0]['document'] = {'version': Unavailable.version, 'arbitrary': 1}
        validators[WORKFLOW].validate(template)
        for invalid in ({'angle': False}, {'angle': 0, 'axis': 'Z'}, {'angle': {'$expr': []}},
                        {'angle': {'$artifact': 'one', 'index': 0, 'name': 'two'}}):
            document['actions'][0]['options'] = invalid
            self.assertFalse(validators[Example.version].is_valid(document))
        self.assertFalse(validators[PARAMETERS].is_valid({'version': PARAMETERS, 'settings': {'n': {'$expr': []}}}))
        self.assertFalse(validators[Command.version].is_valid({'version': Command.version, 'command': []}))
