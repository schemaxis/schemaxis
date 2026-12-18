# Copyright (C) 2026 David L. F. Gaden.
"""Installed programs must identify themselves without executing authored commands."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from schemaxis_core import assess, check, plan, register
from schemaxis_adaptors.native import identify
from schemaxis_adaptors.paraview import ParaView


class Applications(unittest.TestCase):
    def setUp(self):
        self.application = ParaView()
        register(self.application)
        self.template = {'version': 'schemaxis.workflow/2', 'stages': [
            {'id': name, 'document': {'version': self.application.version, 'nodes': [
                {'id': 'body', 'filter': 'wavelet'}]}} for name in ('a', 'b')]}

    def test_newest_supported_release_and_explicit_path_across_two_stages(self):
        releases = [({'version': version}, None) for version in ('5.9.0', '6.1.0', '5.13.3')]
        with (mock.patch.object(self.application, 'supported', ('5.13.3', '5.9.0')),
              mock.patch.object(self.application, 'candidates', return_value=['old', 'future', 'current']),
              mock.patch('schemaxis_adaptors.native.identify', side_effect=releases) as probe):
            report = assess(self.template)
            self.assertEqual(report['problems'], [])
            self.assertEqual(probe.call_count, 3)
            self.assertEqual([item['program'] for item in report['applications'].values()], ['current', 'current'])
        with (mock.patch.dict(os.environ, SCHEMAXIS_PARAVIEW=sys.executable),
              mock.patch('schemaxis_adaptors.native.identify', return_value=({'version': '9.1.0'}, None)) as probe):
            problem, = check(self.template)
            self.assertEqual(problem['code'], 'UNSUPPORTED_APPLICATION_VERSION')
            self.assertEqual(probe.call_count, 1)
            self.assertEqual(probe.call_args.args[0], os.path.abspath(sys.executable))

    def test_serial_readiness_separates_build_from_compatibility(self):
        runtime = {'version': '5.13.2', 'build': 'ParaView test build'}
        with (mock.patch.object(self.application, 'candidates', return_value=['chosen']),
              mock.patch('schemaxis_adaptors.native.identify', return_value=(runtime, None))):
            report = assess(self.template)
        self.assertEqual(report['problems'], [])
        site = report['applications']['a']
        self.assertEqual(site['runtimeIdentity'], runtime)
        self.assertEqual(site['ranks'], 1)
        self.assertEqual(site['compatibility']['status'], 'compatible')
        self.assertIn('limited native evidence', site['compatibility']['reason'])

    def test_planning_and_opt_out_do_not_probe_or_locate(self):
        with mock.patch.object(self.application, 'candidates', side_effect=AssertionError('located')):
            self.assertEqual(check(self.template, readiness=False), [])
            self.assertEqual(plan(self.template).states, 1)

    def test_unrelated_executable_success_and_timeout_are_not_a_version(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder, 'probe.py')
            script.write_text("print('5.13.3')")
            self.assertIsNone(identify(sys.executable, (), str(script))[0])
            script.write_text('import time; time.sleep(30)')
            self.assertIn('timed out', identify(sys.executable, (), str(script), timeout=0.1)[1])

    def test_wrong_program_and_missing_path_are_distinct(self):
        with mock.patch.dict(os.environ, SCHEMAXIS_PARAVIEW=sys.executable):
            self.assertEqual(check(self.template)[0]['code'], 'APPLICATION_INCOMPATIBLE')
        with mock.patch.dict(os.environ, SCHEMAXIS_PARAVIEW='no-such-pvpython'):
            self.assertEqual(check(self.template)[0]['code'], 'APPLICATION_NOT_FOUND')


class Representations(unittest.TestCase):
    """A typed second receiver must not change the original receiver's encoding."""

    def test_multiple_receivers_and_ambiguous_alternatives(self):
        import json
        from schemaxis_adaptors.freecad import FreeCAD
        from schemaxis_adaptors.gmsh import Gmsh
        register(FreeCAD())
        register(Gmsh())
        source = Path(__file__).parents[1] / 'reference' / 'r2' / 'template.json'
        template = json.loads(source.read_text())
        template['stages'][2] = {'id': 'copy', 'document': {'version': 'schemaxis.command/1', 'command': ['true'],
            'inputs': {'solid/input': {'source': {'$artifact': 'cad', 'name': 'step'},
                                       'type': {'meaning': 'solid', 'encoding': 'brep'}}}}}
        checked = plan(template)
        self.assertEqual(list(checked.stages[0].outputs), ['step', 'brep'])
        self.assertNotIn('formats', template['stages'][0]['document'])
        self.assertEqual(checked.stages[1].resolved['nodes'][0]['options']['file'].output['path'], 'model.step')
        self.assertEqual(checked.stages[2].resolved['inputs']['solid/input']['source'].output['path'], 'model.brep')
        self.assertEqual(checked.conversions[0]['to'], 'brep')
        with mock.patch.object(FreeCAD, 'representations', return_value={
                key: {'meaning': 'solid', 'encoding': 'brep'} for key in ('first', 'second')}):
            self.assertEqual(check(template, readiness=False)[0]['code'], 'TYPE_MISMATCH')
