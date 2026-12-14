# Copyright (C) 2026 David L. F. Gaden.
"""Active collection refresh through the standalone viewer's local HTTP routes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from schemaxis_viewer.__main__ import make_server


class LocalRefresh(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.run = self.root/'run'
        (self.run/'jobs').mkdir(parents=True)
        (self.run/'jobs/internal.txt').write_text('working file')
        self.record = self.run/'run.json'
        self.history = self.root/'history.json'
        self.server = make_server(history=self.history)
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    def publish(self, *names, status='running', folder=None):
        """Write a core-style atomic record, with its publications and companions."""
        folder = folder or self.run
        jobs = {}
        for name in names:
            result = folder/f'outputs/{name}/value.txt'
            result.parent.mkdir(parents=True, exist_ok=True)
            if not result.exists():
                result.write_text(name)
            companion = result.with_suffix('.txt.metadata.json')
            if not companion.exists():
                companion.write_text(json.dumps({'name': name}))
            jobs[name] = {'stage': name, 'outputs': {'value': {
                'published': result.relative_to(folder).as_posix(),
                'metadata': companion.relative_to(folder).as_posix()}}}
        temporary = folder/'run.json.part'
        temporary.write_text(json.dumps({'version': 'schemaxis.run/1', 'status': status,
                                          'written': '2026-12-09T18:00:00Z', 'jobs': jobs}))
        temporary.replace(folder/'run.json')

    def request(self, route, *, paths=None, method=None):
        """Read a local Viewer route and return its response bytes."""
        url = urljoin(self.server.viewer_url, route)
        data = None if paths is None else json.dumps({'paths': [str(path) for path in paths]}).encode()
        with urlopen(Request(url, data=data, method=method), timeout=4) as response:
            return response.read()

    def refresh(self, opened):
        """Request the current inventory of an already-open collection."""
        return json.loads(self.request(f'api/inventory?id={opened["id"]}'))

    def stale(self, route):
        """A retired link must reject on both reads and header requests."""
        for method in ('GET', 'HEAD'):
            with self.assertRaises(HTTPError) as caught:
                self.request(route, method=method)
            self.assertIn(caught.exception.code, (404, 409))

    def test_growth_never_retargets_links_or_rewrites_history(self):
        static = self.root/'static'
        static.mkdir()
        (static/'untouched.txt').write_text('static')
        self.publish('z')
        opened = json.loads(self.request('api/open', paths=[static, self.run]))
        original, old_companion = opened['records'][1:]
        self.assertEqual(self.request(original['url']), b'z')
        self.assertEqual(self.request(old_companion['url']), b'{"name": "z"}')
        history = self.history.stat().st_ino, self.history.read_bytes()

        (static/'added.txt').touch()
        self.publish('a', 'z')
        with patch.object(Path, 'rglob', side_effect=AssertionError('refresh rescanned a selected folder')):
            refreshed = self.refresh(opened)
        self.assertEqual([row['name'] for row in refreshed], [
            '1-static/untouched.txt', '2-run/outputs/a/value.txt', '2-run/outputs/a/value.txt.metadata.json',
            '2-run/outputs/z/value.txt', '2-run/outputs/z/value.txt.metadata.json'])
        self.assertEqual(self.request(original['url']), b'z')
        self.assertEqual(self.request(original['url'], method='HEAD'), b'')
        self.assertEqual(self.request(old_companion['url']), b'{"name": "z"}')
        self.assertEqual((self.history.stat().st_ino, self.history.read_bytes()), history)

        self.publish('a')
        self.refresh(opened)
        self.stale(original['url'])
        self.stale(old_companion['url'])
        self.publish('a', 'z')
        reappeared = self.refresh(opened)
        self.assertNotIn(original['url'], [row['url'] for row in reappeared])
        self.stale(original['url'])
        result = next(row for row in reappeared if row.get('stage') == 'z')
        (self.run/'outputs/z/value.txt').write_text('changed bytes')
        self.publish('a', 'z', status='complete')
        finished = self.refresh(opened)
        replacement = next(row for row in finished if row.get('stage') == 'z')
        self.stale(result['url'])
        self.assertEqual(self.request(replacement['url']), b'changed bytes')
        self.publish('b')
        self.assertEqual(self.refresh(opened), finished)

    def test_invalid_record_preserves_scope_until_explicit_open(self):
        other = self.root/'other'
        self.publish('z')
        self.publish('second', folder=other)
        opened = json.loads(self.request('api/open', paths=[self.run, other]))
        self.assertEqual(self.refresh(opened), opened['records'])
        good_record = self.record.read_bytes()
        self.record.write_text('{"version":"schemaxis.run/1",')
        with patch.object(Path, 'rglob', side_effect=AssertionError('refresh broadened its scan')):
            self.assertEqual(self.refresh(opened), opened['records'])
            self.record.unlink()
            self.assertEqual(self.refresh(opened), opened['records'])
            linked = self.root/'elsewhere.json'
            linked.write_bytes(good_record)
            self.record.symlink_to(linked)
            self.assertEqual(self.refresh(opened), opened['records'])
            self.record.unlink()
            self.record.write_bytes(good_record)
            with patch.object(Path, 'read_bytes', side_effect=PermissionError('unreadable')):
                self.assertEqual(self.refresh(opened), opened['records'])
            self.record.write_text('{"version":"schemaxis.run/1",')
            self.publish('second', 'more', folder=other)
            mixed = self.refresh(opened)
            self.assertEqual([row for row in mixed if row['root'] == '1-run'], opened['records'][:2])
            self.assertEqual(len(mixed), 6)

        reopened = json.loads(self.request('api/open', paths=[self.run]))
        self.assertNotEqual(reopened['id'], opened['id'])
        self.assertTrue(reopened['sources'][0]['suspect'])
        internal = next(row for row in reopened['records'] if row['relativePath'] == 'jobs/internal.txt')
        self.assertEqual(self.request(internal['url']), b'working file')

    def test_mixed_duplicates_keep_the_first_input_and_distinct_metadata_role(self):
        self.publish('z')
        path = self.run/'outputs/z/value.txt'
        companion = path.with_suffix('.txt.metadata.json')
        opened = json.loads(self.request('api/open', paths=[path, companion, self.run]))
        ordinary = next(row for row in opened['records'] if row['root'] == 'selected-files' and row['name'] == path.name)
        metadata = next(row for row in opened['records'] if row.get('describes'))
        self.assertEqual(len(opened['records']), 3)
        self.publish('a', 'z')
        refreshed = self.refresh(opened)
        self.assertEqual(len(refreshed), 5)
        self.assertNotIn('3-run/outputs/z/value.txt', [row['name'] for row in refreshed])
        self.assertIn(ordinary, refreshed)
        self.assertIn(metadata, refreshed)
        self.assertEqual(self.request(ordinary['url']), b'z')
        self.assertEqual(self.request(metadata['url']), b'{"name": "z"}')


if __name__ == '__main__':
    unittest.main()
