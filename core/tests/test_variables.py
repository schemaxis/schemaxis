# Copyright (C) 2026 David L. F. Gaden.
"""Layer 3, design 5.2. Inspect the defaults that determine parameter types."""
import json
import unittest
from unittest import mock

from schemaxis_core import Fault, Plan, check, variables
from schemaxis_core.command import Command


def template(**sections):
    """A workflow with a value that only exists when the command has run."""
    document = {'version': Command.version, 'command': ['not-installed'],
                'outputs': {'n': {'path': 'n.json', 'type': 'scalar', 'value': 'json'}}}
    return {'version': 'schemaxis.workflow/2', 'stages': [{'id': 'a', 'document': document}], **sections}


class Variables(unittest.TestCase):
    def test_authored_defaults_keep_the_types_used_to_check_overrides(self):
        workflow = template(dimensions={'x': 2, 'a~/b': {'$expr': 'dimensions.x + 1'}},
                            settings={'x': False, 'y': {'$document': '/dimensions/a~0~1b'},
                                      'flag': {'$expr': 'settings.x'}, 'label': {'$expr': 'text(y)'}},
                            definitions={'origin': [0, 0, 0], 'bounds': {'min': [0, 0, 0], 'max': [1, 1, 1]},
                                         'list': [1, 2, 3, 4, 5, 6]})
        rows = variables(workflow)
        expected = [(section, name, value) for section in ('dimensions', 'settings', 'definitions')
                    for name, value in workflow[section].items()]
        self.assertEqual([(row['section'], row['name'], row['default']) for row in rows], expected)
        self.assertEqual([row['type'] for row in rows],
                         ['scalar', 'scalar', 'boolean', 'scalar', 'boolean', 'string', 'vector', 'box', 'json'])
        rows[1]['default'].clear()
        self.assertEqual(workflow['dimensions']['a~/b'], {'$expr': 'dimensions.x + 1'})
        override = {'version': 'schemaxis.parameters/1', 'dimensions': {'a~/b': 'three'}}
        problem, = check(workflow, override, readiness=False)
        self.assertEqual((problem['code'], problem['location'], problem['observed']['expected']),
                         ('PARAMETER_TYPE', '/dimensions/a~0~1b', rows[1]['type']))

    def test_sweeps_and_late_values_without_scheduling_or_readiness(self):
        workflow = template(settings={'height': {'$analytic': {'type': 'values', 'values': [1, 2]}},
                                      'twice': {'$expr': '2 * height'}, 'result': {'$expr': 'stages.a.n + 1'},
                                      'mixed': {'$sweep': 'table'}},
                            sweeps=[{'name': 'table', 'values': [1, 'two']}])
        with mock.patch.object(Plan, 'schedule', side_effect=AssertionError('scheduled')), \
                mock.patch.object(Command, 'locate', side_effect=AssertionError('located')):
            rows = variables(workflow)
        self.assertEqual([row['type'] for row in rows], ['scalar', 'scalar', 'scalar', 'unknown'])
        self.assertTrue(all('problem' not in row for row in rows))
        self.assertEqual(json.loads(json.dumps(rows)), rows)

    def test_faults_stay_visible_beside_independent_defaults(self):
        workflow = template(settings={'broken': {'$expr': 'missing'}, 'cycle': {'$document': '/settings/cycle'},
                                      'stillKnown': 'hello'})
        broken, cycle, known = variables(workflow)
        self.assertEqual((broken['type'], broken['problem']['code']), ('unknown', 'EXPR_UNKNOWN_NAME'))
        self.assertEqual(cycle['problem']['code'], 'DOCUMENT_CYCLE')
        self.assertEqual(known, {'section': 'settings', 'name': 'stillKnown', 'default': 'hello', 'type': 'string'})
        with self.assertRaises(Fault) as raised:
            variables(template(settings=[]))
        self.assertEqual(raised.exception.code, 'INVALID_WORKFLOW')

    def test_malformed_marker_names_leave_other_defaults_available(self):
        workflow = template(settings={'badSweep': {'$sweep': []}, 'badSeries': {'$analytic': {'type': []}},
                                      'badOutput': {'$artifact': 'a', 'name': []},
                                      'badPath': {'$sweep': 'table', 'path': [[]]}, 'good': 2},
                            sweeps=[{'name': 'table', 'values': [{'x': 1}]}])
        *broken, good = variables(workflow)
        self.assertEqual([row['problem']['code'] for row in broken],
                         ['UNKNOWN_SWEEP', 'UNKNOWN_ANALYTIC', 'UNKNOWN_OUTPUT', 'INVALID_MARKER'])
        self.assertEqual(good['type'], 'scalar')

    def test_oversized_linear_default_is_rejected_before_generation(self):
        spec = {'type': 'linear', 'count': 1000000000, 'start': 0, 'end': 1}
        workflow = template(settings={'tooMany': {'$analytic': spec}, 'good': 3}, maxStates=10)
        with mock.patch('schemaxis_core.sweeps.generate', side_effect=AssertionError('expanded')):
            broken, good = variables(workflow)
        self.assertEqual(broken['problem']['code'], 'EXPANSION_TOO_LARGE')
        self.assertEqual(good['type'], 'scalar')

    def test_each_default_has_its_own_synchronised_sweeps(self):
        first = {'$analytic': {'type': 'values', 'sync': 'pair', 'values': [7, 8]}}
        good = {'$analytic': {'type': 'values', 'sync': 'pair', 'values': [3, 4, 5]}}
        bad = [first, {'$expr': 'missing'}]
        for settings in ({'bad': bad, 'good': good}, {'good': good, 'bad': bad}):
            workflow = template(settings=settings)
            command = workflow['stages'][0]['document']['command']
            command.append({'$expr': 'good'})
            rows = {row['name']: row for row in variables(workflow)}
            self.assertEqual(rows['bad']['problem']['code'], 'EXPR_UNKNOWN_NAME')
            self.assertEqual(rows['good']['type'], 'scalar')
            self.assertEqual(check(workflow, readiness=False), [])
            settings['bad'] = first
            command.append({'$expr': 'bad'})
            problem, = check(workflow, readiness=False)
            self.assertEqual(problem['code'], 'SWEEP_LENGTH_MISMATCH')

    def test_endpoint_too_large_for_linear_interpolation(self):
        spec = {'type': 'linear', 'count': 2, 'start': 0, 'end': 10**309}
        workflow = template(settings={'broken': {'$analytic': spec}, 'good': 3})
        broken, good = variables(workflow)
        self.assertEqual(broken['problem']['code'], 'INVALID_ANALYTIC')
        self.assertEqual(good['type'], 'scalar')
