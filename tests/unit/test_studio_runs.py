# Copyright (C) 2026 David L. F. Gaden.
"""Run listing with damaged records beside healthy runs."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from schemaxis_studio.runs import Runs


class StudioRunsTests(unittest.TestCase):
    def test_listing_preserves_healthy_runs_beside_unreadable_records(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            document = root / 'design.json'
            records = ('[]', 'null', '{', '{"status": "complete", "written": "T"}')
            for index, record in enumerate(records):
                folder = root / 'runs' / f'design-20261209T00000{index}Z'
                folder.mkdir(parents=True)
                (folder / 'run.json').write_text(record, encoding='utf-8')
            (root / 'runs' / 'design-20261209T000004Z').mkdir()

            result = Runs().listing([document])[str(document)]

        self.assertFalse(result['going'])
        self.assertEqual([row['name'] for row in result['runs']],
                         [f'design-20261209T00000{index}Z' for index in range(4)])
        for row in result['runs'][:3]:
            self.assertEqual(row['status'], 'unreadable')
            self.assertIsNone(row['written'])
            self.assertIsNone(row['fault'])
        self.assertEqual(result['runs'][3]['status'], 'complete')
        self.assertEqual(result['runs'][3]['written'], 'T')
