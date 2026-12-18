# Copyright (C) 2026 David L. F. Gaden.
"""Original Studio worker boundary against the pinned core scheduler."""
from contextlib import ExitStack
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from schemaxis import parallel, studio_graph, studio_execution
from schemaxis.artifacts import atomic_json
from schemaxis.dispatch import allocation, resources
from schemaxis.errors import SchemaxisError


def study():
    """Two identical native sources with a consumer of the second source."""
    path = Path(__file__).resolve().parents[2]/'examples/schemaxis/operation-handoff.json'
    doc = json.loads(path.read_text())
    doc['execution'] = {'maxWorkers': 1, 'cpus': 1, 'memoryMB': 1024}
    source = copy.deepcopy(doc['operations'][0])
    source['id'] = 'copy'
    doc['operations'].insert(1, source)
    doc['operations'][2]['document']['nodes'][0]['options']['files'][0]['$artifact'] = 'copy'
    return doc


def native(document, directory, *args):
    """Record the observed allocation and write a small geometry stand-in."""
    directory.mkdir()
    atomic_json(directory/'authored.json', document)
    path = directory/'data.vtp'
    path.write_text('test geometry')
    atomic_json(directory/'verification.json', {'artifacts': [
        {'file': str(path), 'kind': 'geometry', 'sha256': 'test'}]})
    return {'allocation': resources()}


def verify_native(directory, expected):
    """Refuse altered stand-in geometry or altered input on every verification."""
    root = Path(directory)
    if (root/'data.vtp').read_text() != 'test geometry' or json.loads((root/'authored.json').read_text()) != expected:
        raise ValueError('changed operation')
    return json.loads((root/'verification.json').read_text())


class DesktopGraphTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))/'study'
        stack.enter_context(studio_execution.batch_context(studio_execution.BatchScheduler()))
        stack.enter_context(patch('schemaxis.parallel.verify_native', side_effect=verify_native))
        self.runner = stack.enter_context(patch('schemaxis.parallel.run_native', side_effect=native))

    def test_core_links_matching_roots_and_dispatches_verified_consumer(self):
        result = parallel.execute(study(), self.root)
        self.assertEqual(self.runner.call_count, 2)
        self.assertEqual(result['jobs'][1]['sharedWith'], 'produce')
        self.assertEqual(result['jobs'][2]['handoffs'][0]['from'], 'copy')
        for job in result['jobs']:
            self.assertEqual(job['resources'], job['result']['allocation'])
        path = self.root/'.scheduler/run.json'
        record = json.loads(path.read_text())
        self.assertEqual(record['summary']['linked'], 1)
        self.assertEqual(record['summary']['starts'], 2)
        consumer, = [item for item in record['jobs'].values() if item['stage'] == 'consume']
        self.assertEqual(set(consumer['needs']), {'copy'})
        self.assertIsNone(consumer['peakMemoryBytes'])
        self.assertTrue(parallel.verify(self.root)['verified'])
        for target in (path, self.root/'.scheduler/outputs/copy/receipt.json'):
            original = target.read_bytes()
            target.write_text('{}')
            with self.assertRaises(SchemaxisError) as caught:
                parallel.verify(self.root)
            self.assertEqual(caught.exception.fault.code, 'VERIFICATION_FAILED')
            target.write_bytes(original)

    def test_unknown_provenance_or_different_allocation_prevents_sharing(self):
        _, budget, jobs = parallel.work_items(study())
        with patch('schemaxis.parallel.reusable_inputs', return_value=None):
            stages = studio_graph.template(jobs, budget)['stages']
            self.assertNotEqual(stages[0]['document'], stages[1]['document'])
        jobs[1]['resources']['memoryMB'] = 512
        stages = studio_graph.template(jobs, budget)['stages']
        self.assertNotEqual(stages[0]['document'], stages[1]['document'])

    def test_legacy_modes_and_ids_stay_on_previous_executor(self):
        _, _, jobs = parallel.work_items(study())
        self.assertTrue(studio_graph.eligible(jobs))
        self.assertFalse(studio_graph.eligible(jobs[:1]))
        for field, value in (('ranks', 2), ('gpus', 1)):
            changed = copy.deepcopy(jobs)
            changed[0]['resources'][field] = value
            self.assertFalse(studio_graph.eligible(changed))
        for field, value in (('operation', 'old-name'), ('timeIndices', [0])):
            changed = copy.deepcopy(jobs)
            changed[0][field] = value
            self.assertFalse(studio_graph.eligible(changed))

    def test_cancel_before_native_dispatch(self):
        token = threading.Event()
        token.set()
        with allocation({}, token), self.assertRaises(SchemaxisError) as caught:
            parallel.execute(study(), self.root)
        self.assertEqual(caught.exception.fault.code, 'RUNNER_CANCELLED')
        self.runner.assert_not_called()
        self.assertEqual(json.loads((self.root/'.scheduler/run.json').read_text())['status'], 'stopped')
