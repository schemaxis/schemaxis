# Copyright (C) 2026 David L. F. Gaden.
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from schemaxis.console_session import AdaptorConsoleSession
from schemaxis.document_triage import classify, triage
from schemaxis.studio_server import StudioApplication


class DocumentTriage(unittest.TestCase):

    def test_versioned_documents_and_bundle_scan(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / 'study'
            bundle.mkdir()
            manifest = bundle / 'template.json'
            manifest.write_text(json.dumps({'version': 'schemaxis.workflow-template/1', 'id': 'example',
                'revision': 2, 'workflow': 'absent.json', 'parameters': {'width': {}}}))
            values = bundle / 'case.json'
            values.write_text(json.dumps({'version': 'schemaxis.workflow-values/1',
                'template': {'id': 'example', 'revision': 2}, 'values': {'width': 4}}))
            input_path = root / 'reader.schemaxis'
            input_path.write_text('{"version":"schemaxis/1","nodes":[],"scenes":[]}')
            (root / 'design.json').write_text('{"version":"schemaxis.workflow-design/1"}')
            (root / 'generic.json').write_text('{"width":4}')
            (root / 'mirror').symlink_to(bundle, target_is_directory=True)
            result = triage([root, root / 'mirror', root / 'generic.json'])
            self.assertEqual([item['kind'] for item in result['files']],
                             ['workflow-design', 'adaptor-input', 'case-parameters', 'workflow-template'])
            self.assertEqual([item['code'] for item in result['faults']], ['INVALID_TEMPLATE_PATH', 'UNKNOWN_VERSION'])
            self.assertEqual(result['files'][1]['provider'], 'paraview')
            record, source = classify(bundle)
            self.assertEqual((record['folder'], record['workflow'], record['keys']), (str(bundle), 'absent.json', ['width']))
            self.assertEqual(source, manifest.read_text())

    def test_scan_skips_repository_metadata_and_prioritises_direct_inputs(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            metadata = root / '.git'
            metadata.mkdir()
            for index in range(4):
                (metadata / str(index)).touch()
            (root / 'input.json').write_text('{"version":"schemaxis/1"}')
            with patch('schemaxis.document_triage.SCAN_LIMIT', 2):
                result = triage([root])
            self.assertEqual(result['faults'], [])
            self.assertEqual([item['kind'] for item in result['files']], ['adaptor-input'])
            metadata.rename(root / 'archive')
            with patch('schemaxis.document_triage.SCAN_LIMIT', 2):
                result = triage([root])
            self.assertEqual(result['faults'][0]['code'], 'SCAN_LIMIT')
            self.assertEqual([item['kind'] for item in result['files']], ['adaptor-input'])

    def test_bad_file_and_scan_limit(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            duplicate = root / 'duplicate.json'
            duplicate.write_text('{"version":"schemaxis/1","version":"schemaxis/1"}')
            self.assertEqual(triage([duplicate])['faults'][0]['code'], 'INVALID_SOURCE')
            (root / 'unrelated.md').write_text('contents')
            with patch('schemaxis.document_triage.SCAN_LIMIT', 1):
                result = triage([root, duplicate])
                self.assertEqual([item['code'] for item in result['faults']], ['SCAN_LIMIT', 'INVALID_SOURCE'])

    def test_passive_studio_open_does_not_import_manifest_or_case_values(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'template.json'
            manifest.write_text('{"version":"schemaxis.workflow-template/1","id":"sample","workflow":"/unreadable"}')
            values = root / 'values.json'
            values.write_text('{"version":"schemaxis.workflow-values/1","values":{"width":2}}')
            with AdaptorConsoleSession(root / 'workspace', provider='paraview') as session:
                app = StudioApplication(session)
                try:
                    before = app.light_state()['documents']
                    self.assertEqual(app.documents({'action': 'open', 'file': str(root)})['view'], 'file-inspection')
                    case = app.documents({'action': 'inspect-file', 'file': str(values)})
                    self.assertEqual((case['kind'], case['keys']), ('case-parameters', ['width']))
                    self.assertEqual(app.light_state()['documents'], before)
                finally:
                    app.close()
