# Copyright (C) 2026 David L. F. Gaden.
"""Launch the full Studio and preview with their respective CLI options."""
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from schemaxis_studio import __main__ as studio


class DesktopLaunchTests(unittest.TestCase):
    def test_full_studio_uses_the_scheduler_and_keeps_a_desktop_workspace(self):
        with TemporaryDirectory() as state, patch.dict(os.environ, XDG_STATE_HOME=state), \
                patch.object(studio, 'find_spec'), patch('schemaxis.console.AdaptorConsoleSession') as session, \
                patch('schemaxis.studio_server.serve') as serve:
            studio.main([])
            session.assert_called_once_with(Path(state) / 'schemaxis' / 'studio', scheduler=True)
            serve.assert_called_once_with(session.return_value, 0, open_path=None, read_only=False, open_browser=True)
            session.return_value.close.assert_called_once_with()

    def test_isolated_launch_forwards_file_and_controls_and_closes_on_failure(self):
        with patch.object(studio, 'find_spec'), patch('schemaxis.console.AdaptorConsoleSession') as session, \
                patch('schemaxis.studio_server.serve', side_effect=OSError('port unavailable')) as serve, \
                redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as caught:
            studio.main(['original.json', '--workspace', 'session', '--no-browser', '--port', '43210',
                         '--read-only', '--isolated'])
        self.assertEqual(caught.exception.code, 1)
        self.assertIn('port unavailable', stderr.getvalue())
        session.assert_called_once_with(Path('session'), scheduler=False)
        serve.assert_called_once_with(session.return_value, 43210, open_path=Path.cwd() / 'original.json',
                                      read_only=True, open_browser=False)
        session.return_value.close.assert_called_once_with()

    def test_preview_selection_by_flag_and_new_document_version(self):
        with TemporaryDirectory() as directory, patch.object(studio, 'run_desktop') as desktop, \
                patch.object(studio, 'run_preview') as preview:
            path = Path(directory) / 'document.json'
            studio.main(['--preview', '--no-browser'])
            self.assertIsNone(preview.call_args.args[1].file)
            for version in ('schemaxis.workflow/2', 'schemaxis.parameters/1'):
                with self.subTest(version=version):
                    path.write_text(json.dumps({'version': version}))
                    studio.main([str(path), '--no-browser'])
                    self.assertEqual(preview.call_args.args[1].file, path)
            self.assertEqual(preview.call_count, 3)
            desktop.assert_not_called()
            path.write_text(json.dumps({'version': 'schemaxis.workflow/1'}))
            studio.main([str(path), '--no-browser'])
            desktop.assert_called_once()

    def test_missing_file_lock_has_a_preview_hint_without_opening_workspace(self):
        with patch.object(studio, 'find_spec', return_value=None), redirect_stderr(io.StringIO()) as stderr, \
                self.assertRaises(SystemExit) as caught:
            studio.main(['--no-browser'])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('requires POSIX fcntl workspace locking', stderr.getvalue())
        self.assertIn('--preview', stderr.getvalue())

    def test_scheduler_entry_points_leave_manifest_plugins_and_their_faults_visible(self):
        from schemaxis.adaptors import registry

        fixture_root = Path(__file__).resolve().parents[1] / 'fixtures' / 'plugin_adaptor'
        scheduler = SimpleNamespace(name='freecad', value='schemaxis_adaptors.freecad:FreeCAD',
                                    dist=SimpleNamespace(name='schemaxis_adaptors'))
        independent = SimpleNamespace(name='fixtureplugin', value='independent.scheduler:Fixture [optional]',
                                      dist=SimpleNamespace(name='independent-scheduler'))
        manifest = SimpleNamespace(name='fixtureplugin', value='schemaxis_fixture_plugin',
                                   dist=SimpleNamespace(name='schemaxis-fixture-plugin'))
        broken = SimpleNamespace(name='broken', value='broken_manifest:',
                                 dist=SimpleNamespace(name='broken-manifest'))
        with patch('importlib.metadata.entry_points', return_value=[scheduler, independent, manifest, broken]), \
                patch.object(sys, 'path', [str(fixture_root), *sys.path]):
            entries = registry.plugin_entry_points()
            faults = []
            adaptors = registry.load_registry(plugins=entries, faults=faults)
        self.assertEqual(adaptors['freecad']['source'], 'builtin')
        self.assertEqual(adaptors['fixtureplugin']['source'], 'plugin:schemaxis-fixture-plugin')
        self.assertEqual([(fault.code, fault.observed['id']) for fault in faults], [('INVALID_ADAPTOR', 'broken')])
