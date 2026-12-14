# Copyright (C) 2026 David L. F. Gaden.
"""Layer 4 regression tests for run status, cancellation and handoff."""

from concurrent.futures import Future
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call, patch
from uuid import uuid4

from mcp.server.mcpserver.exceptions import ToolError

from schemaxis_mcp.server import RunRecordError, Runs


class StatusHandoff(unittest.TestCase):
    """Sample run records and active identity under one admission lock."""

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.runs = Runs(self.root, self.root)
        self.addCleanup(self.runs.close)
        self.previous = uuid4().hex
        self.folder = self.root / self.previous
        self.folder.mkdir()
        self.future = Future()
        self.handle = Mock()
        self.runs.active[self.previous] = self.handle, self.future

    @contextmanager
    def next_run_admitted(self):
        """Publish the prior record and admit the next run just before status takes the lock."""
        (self.folder / 'run.json').write_text('{"status": "complete", "jobs": {}}', encoding='utf-8')
        self.future.set_result(None)
        del self.runs.active[self.previous]
        self.runs.active[uuid4().hex] = None, self.future
        yield

    def test_status_sees_record_published_during_handoff(self):
        with patch.object(self.runs, 'lock', self.next_run_admitted()):
            status = self.runs.run_status(self.previous)
        self.assertEqual(status['status'], 'complete')
        self.assertNotIn('activeJobs', status)

    def test_completed_future_allows_next_run_with_malformed_previous_record(self):
        (self.folder / 'run.json').write_text('{', encoding='utf-8')
        self.future.set_result(None)
        with patch.object(self.runs, 'execute', return_value=None):
            started = self.runs.run({})
        self.assertNotEqual(started['run_id'], self.previous)

    def test_stop_with_unreadable_record_and_do_not_stop_later_run(self):
        (self.folder / 'run.json').write_text('{', encoding='utf-8')
        with self.assertRaisesRegex(RunRecordError, self.previous):
            self.runs.run_status(self.previous)
        with self.assertRaisesRegex(ToolError, "A run is active"):
            self.runs.run({})
        reply = self.runs.stop_run(self.previous)
        self.assertTrue(reply['requested'])
        self.assertIsNone(reply['status'])
        self.assertIn(self.previous, reply['recordError'])
        self.handle.stop.assert_called_once_with()

        self.future.set_result(None)
        later_handle = Mock()
        self.runs.active[uuid4().hex] = later_handle, Future()
        self.assertFalse(self.runs.stop_run(self.previous)['requested'])
        later_handle.stop.assert_not_called()

    def test_stop_before_reading_incomplete_record(self):
        (self.folder / 'run.json').write_text('{"status": "complete"}', encoding='utf-8')
        with patch.object(self.runs, 'record', wraps=self.runs.record) as record:
            calls = Mock()
            calls.attach_mock(self.handle.stop, 'stop')
            calls.attach_mock(record, 'record')
            reply = self.runs.stop_run(self.previous)
        self.assertEqual(calls.mock_calls, [call.stop(), call.record(self.previous)])
        self.assertTrue(reply['requested'])
        self.assertIsNone(reply['status'])
        self.assertIn(self.previous, reply['recordError'])

    def test_non_object_record_is_unreadable_to_inquiries(self):
        for contents in ('[]', 'null'):
            with self.subTest(contents=contents):
                (self.folder / 'run.json').write_text(contents, encoding='utf-8')
                with self.assertRaisesRegex(RunRecordError, self.previous):
                    self.runs.run_status(self.previous)
                with self.assertRaisesRegex(RunRecordError, self.previous):
                    self.runs.list_outputs(self.previous)
                reply = self.runs.stop_run(self.previous)
                self.assertTrue(reply['requested'])
                self.assertIsNone(reply['status'])
                self.assertIn(self.previous, reply['recordError'])

    def test_pre_record_failure_is_labelled(self):
        self.future.set_result(None)
        started = self.runs.run({})
        self.runs.active[started['run_id']][1].result(timeout=5)
        status = self.runs.run_status(started['run_id'])
        self.assertEqual(status['status'], 'failed')
        self.assertEqual(status['fault']['code'], 'INVALID_WORKFLOW')
        self.assertEqual(status['serverFault'], status['fault'])
        self.assertNotIn('recordStatus', status)

    def test_server_failure_preserves_the_last_recorded_status(self):
        self.write_progress_record('running', ['held'])
        fault = {'code': 'RUN_ERROR', 'message': 'unexpected failure'}
        self.future.set_result(fault)
        status = self.runs.run_status(self.previous)
        self.assertEqual(status['status'], 'failed')
        self.assertEqual(status['recordStatus'], 'running')
        self.assertEqual(status['written'], 'T')
        self.assertEqual(status['serverFault'], fault)
        self.assertNotIn('activeJobs', status)

    def write_progress_record(self, status, active, finished=('done',)):
        """Write an observed state at a fixed timestamp."""
        record = {'version': 'schemaxis.run/1', 'status': status, 'written': 'T',
                  'jobs': {identity: {} for identity in finished},
                  'plan': {'jobs': [{'id': identity} for identity in ('held', 'done')]},
                  'activeJobs': active}
        (self.folder / 'run.json').write_text(json.dumps(record), encoding='utf-8')

    def test_active_jobs_change_at_the_same_written_timestamp(self):
        self.write_progress_record('running', ['held', 'done'], finished=())
        both = self.runs.run_status(self.previous)
        self.write_progress_record('running', ['held'])
        one = self.runs.run_status(self.previous)
        self.assertEqual(both['written'], one['written'])
        self.assertEqual(both['activeJobs'], ['held', 'done'])
        self.assertEqual(one['activeJobs'], ['held'])

    def test_optional_active_jobs_are_only_returned_when_consistent(self):
        for active in (['held'], []):
            with self.subTest(active=active):
                self.write_progress_record('running', active)
                status = self.runs.run_status(self.previous)
                self.assertEqual(status['activeJobs'], active)
                self.assertEqual(status['completedJobs'], 1)
        for active in (None, 'held', ['held', 'held'], ['held', {}], ['unknown'], ['done']):
            with self.subTest(active=active):
                self.write_progress_record('running', active)
                self.assertNotIn('activeJobs', self.runs.run_status(self.previous))
        self.write_progress_record('complete', ['held'])
        self.assertNotIn('activeJobs', self.runs.run_status(self.previous))
        self.write_progress_record('complete', [])
        self.assertEqual(self.runs.run_status(self.previous)['activeJobs'], [])


if __name__ == '__main__':
    unittest.main()
