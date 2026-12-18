# Copyright (C) 2026 David L. F. Gaden.
"""Exercise the desktop publication path with a configured native installation."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from schemaxis.adaptors import paraview, registry
from schemaxis.adaptors.paraview.mvp.runners import publication_interpreter
from schemaxis.adaptors.paraview.studio_batch import interpreter_for, retain_failure
from schemaxis.console_session import AdaptorConsoleSession
from schemaxis.errors import SchemaxisError


class DesktopBatchTests(unittest.TestCase):
    def test_failed_job_retains_the_native_detail_for_workbench(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            receipt = root / 'verification.json'
            receipt.write_text('{}')
            native = root / 'scheduler/jobs/studio-abc/native/verification.json'
            native.parent.mkdir(parents=True)
            fault = {'code': 'VERIFICATION_FAILED', 'message': 'CSV cell differs from input',
                     'location': '$', 'phase': 'pipeline', 'observed': {'row': 0, 'column': 'RTData'}}
            native.write_text(json.dumps({'status': 'failed', 'fault': {'code': 'incomplete'}}))
            retain_failure(root)
            self.assertEqual(json.loads(receipt.read_text()), {})
            native.write_text(json.dumps({'status': 'failed', 'fault': fault}))
            retain_failure(root)
            self.assertEqual(json.loads(receipt.read_text())['fault'], fault)

    def test_missing_configured_program_never_falls_back_to_another_installation(self):
        template = Path(paraview.__file__).parent / 'studio/templates/slice-sweep.json'
        document = json.loads(template.read_text())
        document['sweeps'][0]['series']['count'] = 2
        with TemporaryDirectory() as directory:
            root = Path(directory)
            selected = root / 'selected'
            selected.mkdir()
            fallback = root / 'pvbatch'
            fallback.touch(mode=0o700)
            with (patch.dict(os.environ, {'SCHEMAXIS_PARAVIEW_ROOTS': str(root), 'PATH': ''}),
                  patch('subprocess.Popen', side_effect=AssertionError('unexpected launch'))):
                with self.assertRaises(SchemaxisError) as scheduled:
                    interpreter_for([selected])
                with self.assertRaises(SchemaxisError) as isolated:
                    registry.run(document, root / 'output', locations={'paraview': [str(selected)]})
                self.assertEqual(publication_interpreter().executable, str(fallback))
            self.assertEqual(scheduled.exception.fault.code, 'INTERPRETER_NOT_FOUND')
            self.assertEqual(isolated.exception.fault.code, 'INTERPRETER_NOT_FOUND')
            self.assertFalse((root / 'output').exists())

    @unittest.skipUnless(os.environ.get('SCHEMAXIS_LIVE_PARAVIEW'), 'set SCHEMAXIS_LIVE_PARAVIEW to a ParaView bin directory')
    def test_workbench_schedule_and_reopen(self):
        template = Path(paraview.__file__).parent / 'studio/templates/slice-sweep.json'
        document = json.loads(template.read_text())
        document['sweeps'][0]['series']['count'] = 2
        with TemporaryDirectory() as directory:
            workspace = Path(directory)
            source = workspace / 'slices.json'
            source.write_text(json.dumps(document))
            with AdaptorConsoleSession(workspace, provider='paraview', scheduler=True,
                                       executable=os.environ['SCHEMAXIS_LIVE_PARAVIEW']) as studio:
                studio.new('slices', 'paraview')
                studio.open(source)
                studio.preview(batch=True)
                target = Path(studio._verified_checkpoint()['directory'])
            self.assertTrue(registry.verify(target)['verified'])
            receipt = json.loads((target / 'verification.json').read_text())
            self.assertEqual(len(receipt['artifacts']), 6)
            record = target / 'scheduler/run.json'
            original = record.read_bytes()
            data = json.loads(original)
            job, = data['jobs'].values()
            job['inputs']['unexpected'] = '0' * 64
            record.write_text(json.dumps(data))
            self.assert_rejected(target)
            with AdaptorConsoleSession(workspace) as reopened, self.assertRaises(SchemaxisError) as caught:
                reopened._verified_checkpoint()
            self.assertEqual(caught.exception.fault.code, 'VERIFICATION_FAILED')
            record.write_bytes(original)
            published = target / 'scheduler/outputs/studio/native/extra.txt'
            published.write_text('unexpected file')
            self.assert_rejected(target)
            published.unlink()
            self.assertTrue(registry.verify(target)['verified'])

    def assert_rejected(self, target):
        """Require a structured fault when saved evidence differs from the submission."""
        with self.assertRaises(SchemaxisError) as caught:
            registry.verify(target)
        self.assertEqual(caught.exception.fault.code, 'VERIFICATION_FAILED')
