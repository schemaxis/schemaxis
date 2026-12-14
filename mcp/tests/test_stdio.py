# Copyright (C) 2026 David L. F. Gaden.
"""Layer 4 acceptance through the installed stdio server and native ParaView only."""

import asyncio
from base64 import b64decode
from contextlib import contextmanager
from copy import deepcopy
import csv
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest

from mcp import Client, StdioServerParameters


TOOLS = {'describe_workflow', 'find_operation', 'describe_operation', 'check', 'plan', 'run',
         'run_status', 'stop_run', 'list_outputs', 'read_output'}
# The quick stage waits for a marker written at entry to the long command.
QUICK = r"""
import pathlib
import sys
import time

until = time.monotonic() + 8
while not list(pathlib.Path('..').glob('hold-*/begun')):
    if time.monotonic() >= until:
        raise RuntimeError('the long command did not start')
    time.sleep(0.02)
label = sys.argv[1] if len(sys.argv) > 1 else 'aé🙂z'
pathlib.Path('ready.txt').write_bytes((label + '\n').encode('utf-8'))
"""
LONG = """
import pathlib
import time

pathlib.Path('begun').touch()
time.sleep(30)
pathlib.Path('late.txt').write_bytes(b'late output')
"""
HELD = """
import os
from pathlib import Path
import sys
import time

Path('begun').write_text(str(os.getpid()))
until = time.monotonic() + 20
while not Path(sys.argv[1]).exists():
    if time.monotonic() >= until:
        raise RuntimeError('the test did not release the command')
    time.sleep(0.02)
Path('late.txt').write_text(sys.argv[2])
"""
GATED_SERVER = """
from pathlib import Path
import sys
import time

from schemaxis_mcp.server import Runs, main

execute = Runs.execute
gate = Path(sys.argv.pop(1))


def delayed(runs, handle, run_id, template, parameters, readiness):
    gate.with_name('accepted').write_text(run_id)
    until = time.monotonic() + 10
    while not gate.exists():
        if time.monotonic() >= until:
            raise RuntimeError('the test did not release the accepted run')
        time.sleep(0.02)
    return execute(runs, handle, run_id, template, parameters, readiness)


Runs.execute = delayed
main()
"""


@contextmanager
def evidence():
    """Optionally retain each acceptance run under the caller's evidence directory."""
    if root := os.environ.get('SCHEMAXIS_MCP_TEST_RUNS'):
        yield Path(root)
    else:
        with TemporaryDirectory(prefix='schemaxis-mcp-') as root:
            yield Path(root)


def stop_workflow(workflow_version):
    """Build a trusted-local workflow with a published output and an active long stage."""
    stages = []
    for stage, path, code in (('publish', 'ready.txt', QUICK), ('hold', 'late.txt', LONG)):
        stages.append({'id': stage, 'document': {'version': 'schemaxis.command/1',
                       'command': [sys.executable, '-c', code],
                       'outputs': {'file': {'path': path, 'type': 'text'}}}})
    return {'version': workflow_version, 'execution': {'maxWorkers': 2, 'cpus': 2}, 'stages': stages}


def held_workflow(version, release, label):
    """Make independently releasable commands with identifiable published outputs."""
    workflow = stop_workflow(version)
    publish, hold = workflow['stages']
    publish['document']['command'] = [sys.executable, '-c', QUICK, label]
    hold['document']['command'] = [sys.executable, '-c', HELD, str(release), label]
    return workflow


class Acceptance(unittest.IsolatedAsyncioTestCase):
    """Author, run, observe, stop and read a workflow using only MCP calls."""

    async def call(self, client, tool, **arguments):
        result = await client.call_tool(tool, arguments)
        self.assertFalse(result.is_error, result.content)
        return result.structured_content

    async def operation(self, client, query, kind):
        result = await self.call(client, 'find_operation', query=query, kind=kind)
        operation, = result['operations']
        return await self.call(client, 'describe_operation',
                               **{key: operation[key] for key in ('adaptor', 'kind', 'name')})

    async def wait(self, client, run_id, completed_jobs=None, active_count=None):
        seen = []
        deadline = asyncio.get_running_loop().time() + 15
        while asyncio.get_running_loop().time() < deadline:
            status = await self.call(client, 'run_status', run_id=run_id)
            seen.append(status['status'])
            if status['status'] in {'complete', 'failed', 'stopped'}:
                return status, seen
            if (status['status'] == 'running' and status['completedJobs'] == completed_jobs
                    and (active_count is None or len(status.get('activeJobs', [])) == active_count)):
                return status, seen
            await asyncio.sleep(0.025)
        self.fail(f'Run {run_id} exceeded the polling deadline. Last status {status}')

    async def read(self, client, run_id, output, encoding, length=1024):
        """Read all pages and verify the declared content hash."""
        data = bytearray()
        offset = 0
        while offset is not None:
            chunk = await self.call(client, 'read_output', run_id=run_id, output_id=output['id'],
                                    offset=offset, length=length, encoding=encoding)
            self.assertEqual(chunk['encoding'], encoding)
            self.assertEqual(chunk['offset'], offset)
            page = chunk['data']
            data.extend(page.encode('utf-8') if encoding == 'utf-8' else b64decode(page, validate=True))
            next_offset = chunk['next_offset']
            self.assertTrue(next_offset is None or next_offset > offset)
            offset = next_offset
        self.assertEqual(sha256(data).hexdigest(), output['sha256'])
        return bytes(data)

    async def test_discovery_slice_and_stop(self):
        executable = shutil.which('schemaxis-mcp', path=str(Path(sys.executable).parent))
        self.assertIsNotNone(executable, 'Install the mcp package in the test interpreter environment.')
        environment = {key: os.environ[key] for key in ('SCHEMAXIS_PARAVIEW',) if key in os.environ}
        with evidence() as root:
            stdio = StdioServerParameters(command=executable, args=['--runs', str(root)], env=environment)
            async with Client(stdio, read_timeout_seconds=10) as client:
                tools = await client.list_tools()
                self.assertEqual({tool.name for tool in tools.tools}, TOOLS)
                await self.exercise(client)

    async def test_overlapping_runs(self):
        executable = str(Path(sys.executable).with_name('schemaxis-mcp'))
        with evidence() as evidence_root:
            root = evidence_root / 'overlap'
            root.mkdir()
            stdio = StdioServerParameters(command=executable, args=['--runs', str(root), '--max-runs', '2'])
            async with Client(stdio, read_timeout_seconds=10) as client:
                version = (await self.call(client, 'describe_workflow'))['template']['version']
                runs = {}
                for label in ('first', 'second'):
                    template = held_workflow(version, root / f'release-{label}', label)
                    runs[label] = (await self.call(client, 'run', template=template))['run_id']
                markers, active_ids = [], []
                for label, run_id in runs.items():
                    status, _ = await self.wait(client, run_id, completed_jobs=1, active_count=1)
                    self.assertEqual((status['status'], status['completedJobs']), ('running', 1), status)
                    record = json.loads((root / run_id / 'run.json').read_text())
                    identity, = status['activeJobs']
                    self.assertEqual(status['activeJobs'], record['activeJobs'])
                    self.assertEqual([job['stage'] for job in record['plan']['jobs'] if job['id'] == identity],
                                     ['hold'])
                    self.assertEqual(set(status), {'run_id', 'status', 'written', 'summary', 'completedJobs',
                                                   'activeJobs'})
                    active_ids.append(identity)
                    output, = (await self.call(client, 'list_outputs', run_id=run_id))['outputs']
                    self.assertEqual(await self.read(client, run_id, output, 'utf-8'), f'{label}\n'.encode())
                    marker, = (root / run_id / 'jobs').glob('hold-*/begun')
                    markers.append(marker.read_text())
                self.assertEqual(len(set(markers)), 2)
                self.assertEqual(len(set(active_ids)), 2)
                refused = await client.call_tool('run', {'template': template})
                self.assertTrue(refused.is_error)
                self.assertIn('All 2 run slots are occupied', str(refused.content))
                first, second = runs.values()
                stop = await self.call(client, 'stop_run', run_id=first)
                self.assertTrue(stop['requested'], stop)
                first_status, _ = await self.wait(client, first)
                self.assertEqual(first_status['status'], 'stopped', first_status)
                self.assertEqual(first_status['activeJobs'], [])
                second_status = await self.call(client, 'run_status', run_id=second)
                self.assertEqual(second_status['status'], 'running', second_status)
                self.assertEqual(second_status['activeJobs'], active_ids[1:])
                (root / 'release-second').touch()
                second_status, _ = await self.wait(client, second)
                self.assertEqual(second_status['status'], 'complete', second_status)
                self.assertEqual(second_status['activeJobs'], [])
                outputs = (await self.call(client, 'list_outputs', run_id=second))['outputs']
                late, = [output for output in outputs if output['stage'] == 'hold']
                self.assertEqual(await self.read(client, second, late, 'utf-8'), b'second')
                print(f'Independent held PIDs {markers} with active job IDs {active_ids}. '
                      f'First {first} stopped, second {second} completed.')

    async def test_jobs_advance_in_run_record(self):
        executable = str(Path(sys.executable).with_name('schemaxis-mcp'))
        with evidence() as evidence_root:
            root = evidence_root / 'progress'
            root.mkdir()
            stdio = StdioServerParameters(command=executable, args=['--runs', str(root)])
            async with Client(stdio, read_timeout_seconds=10) as client:
                version = (await self.call(client, 'describe_workflow'))['template']['version']
                first_release, second_release = root / 'first', root / 'second'
                template = held_workflow(version, second_release, 'second')
                first, _ = template['stages']
                first['document']['command'] = [sys.executable, '-c', HELD, str(first_release), 'first']
                first['document']['outputs']['file']['path'] = 'late.txt'
                run_id = (await self.call(client, 'run', template=template))['run_id']
                path = root / run_id / 'run.json'
                try:
                    both, _ = await self.wait(client, run_id, completed_jobs=0, active_count=2)
                    self.assertEqual(both['activeJobs'], json.loads(path.read_text())['activeJobs'])
                    first_release.touch()
                    one, _ = await self.wait(client, run_id, completed_jobs=1, active_count=1)
                    self.assertEqual(one['activeJobs'], json.loads(path.read_text())['activeJobs'])
                    self.assertLess(set(one['activeJobs']), set(both['activeJobs']))
                    print(f"Active jobs {both['activeJobs']} at {both['written']} -> "
                          f"{one['activeJobs']} at {one['written']}.")
                finally:
                    first_release.touch()
                    second_release.touch()
                complete, _ = await self.wait(client, run_id)
                self.assertEqual((complete['status'], complete['activeJobs']), ('complete', []))
                self.assertEqual(complete['activeJobs'], json.loads(path.read_text())['activeJobs'])

    async def test_cancellation_before_first_record(self):
        with evidence() as evidence_root:
            root = evidence_root / 'pre-record'
            root.mkdir()
            gate = root / 'release'
            stdio = StdioServerParameters(command=sys.executable,
                                          args=['-c', GATED_SERVER, str(gate), '--runs', str(root)])
            async with Client(stdio, read_timeout_seconds=10) as client:
                version = (await self.call(client, 'describe_workflow'))['template']['version']
                template = stop_workflow(version)
                run_id = (await self.call(client, 'run', template=template))['run_id']
                try:
                    status = await self.call(client, 'run_status', run_id=run_id)
                    self.assertEqual(status, {'run_id': run_id, 'status': 'starting', 'completedJobs': 0})
                    self.assertFalse((root / run_id / 'run.json').exists())
                    refused = await client.call_tool('run', {'template': template})
                    self.assertTrue(refused.is_error)
                    self.assertIn('A run is active', str(refused.content))
                    self.assertEqual(await self.call(client, 'stop_run', run_id=run_id),
                                     {'requested': True, 'status': 'starting'})
                finally:
                    gate.touch()
                stopped, _ = await self.wait(client, run_id)
                self.assertEqual((stopped['status'], stopped['completedJobs']), ('stopped', 0), stopped)
                self.assertFalse(list((root / run_id / 'jobs').iterdir()))
                self.assertEqual((root / 'accepted').read_text(), run_id)
                print(f'Cancelled {run_id} before its one-shot handle ran. No command started.')

    async def test_shutdown_cancels_all_owned_runs(self):
        executable = str(Path(sys.executable).with_name('schemaxis-mcp'))
        with evidence() as evidence_root:
            root = evidence_root / 'shutdown'
            root.mkdir()
            stdio = StdioServerParameters(command=executable, args=['--runs', str(root), '--max-runs', '2'])
            ids = []
            async with Client(stdio, read_timeout_seconds=10) as client:
                version = (await self.call(client, 'describe_workflow'))['template']['version']
                for label in ('left', 'right'):
                    template = held_workflow(version, root / f'release-{label}', label)
                    ids.append((await self.call(client, 'run', template=template))['run_id'])
                for run_id in ids:
                    status, _ = await self.wait(client, run_id, completed_jobs=1)
                    self.assertEqual(status['status'], 'running', status)
            for run_id in ids:
                record = json.loads((root / run_id / 'run.json').read_text())
                self.assertEqual(record['status'], 'stopped', record)
                marker, = (root / run_id / 'jobs').glob('hold-*/begun')
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(marker.read_text()), 0)
            print(f'Stdio shutdown stopped both owned runs {ids}.')

    async def exercise(self, client):
        guide = await self.call(client, 'describe_workflow')
        wavelet = await self.operation(client, 'generated test data', 'source')
        cut = await self.operation(client, 'cutting plane', 'filter')
        export = await self.operation(client, 'csv', 'export')
        template, parameters = guide['template'], guide['parameters']
        sweep, = template['settings']
        source = dict(wavelet['fragment'], id='data')
        sliced = dict(cut['fragment'], id='cut', inputs={'input': source['id']},
                      options={'origin': [{'$expr': sweep}, 0, 0], 'normal': [1, 0, 0]})
        table = dict(export['fragment'], id='points', input=sliced['id'])
        template['stages'][0]['document'] = {'version': wavelet['documentVersion'],
                                           wavelet['collection']: [source, sliced],
                                           export['collection']: [table]}
        positions = (-3.5, 4.5)
        parameters['settings'][sweep]['$analytic']['values'] = list(positions)
        self.assertEqual(await self.call(client, 'check', template=template, parameters=parameters),
                         {'ok': True, 'faults': []})
        planned = await self.call(client, 'plan', template=template, parameters=parameters)
        self.assertEqual((planned['plan']['states'], len(planned['plan']['jobs'])), (2, 2))
        together, observed = await self.wait(client, (await self.call(
            client, 'run', template=template, parameters=parameters))['run_id'])
        self.assertEqual(together['status'], 'complete', together)
        self.assertIn('running', observed)
        self.assertTrue(together['written'])
        outputs = (await self.call(client, 'list_outputs', run_id=together['run_id']))['outputs']
        self.assertEqual(len(outputs), 2)
        alone_starts, field_means = 0, []
        for state, position in enumerate(positions):
            output, = [item for item in outputs if item['states'] == [state]]
            data = await self.read(client, together['run_id'], output, 'utf-8')
            field_means.append(self.check_slice(data, position))
            single = deepcopy(parameters)
            single['settings'][sweep] = position
            alone, _ = await self.wait(client, (await self.call(
                client, 'run', template=template, parameters=single))['run_id'])
            self.assertEqual(alone['status'], 'complete', alone)
            alone_starts += alone['summary']['starts']
            self.assertEqual((alone['summary']['run'], alone['summary']['linked']), (1, 0))
            lone_output, = (await self.call(client, 'list_outputs', run_id=alone['run_id']))['outputs']
            self.assertEqual(await self.read(client, alone['run_id'], lone_output, 'base64'), data)
        self.assertNotAlmostEqual(*field_means)
        self.assertEqual((together['summary']['starts'], alone_starts), (1, 0))
        print(f"Slice verified at x={positions}. Native starts together=1, sequential={alone_starts}. "
              f"Run {together['run_id']}")

        cancellation = stop_workflow(template['version'])
        run_id = (await self.call(client, 'run', template=cancellation))['run_id']
        progress, _ = await self.wait(client, run_id, completed_jobs=1)
        self.assertEqual((progress['status'], progress['completedJobs']), ('running', 1), progress)
        request = await self.call(client, 'stop_run', run_id=run_id)
        self.assertTrue(request['requested'], request)
        self.assertIn(request['status'], ('running', 'stopped'), request)
        stopped, _ = await self.wait(client, run_id)
        self.assertEqual((stopped['status'], stopped['fault']['code'], stopped['completedJobs']),
                         ('stopped', 'RUN_STOPPED', 1), stopped)
        retained, = (await self.call(client, 'list_outputs', run_id=run_id))['outputs']
        self.assertEqual(await self.read(client, run_id, retained, 'utf-8', length=2), 'aé🙂z\n'.encode('utf-8'))
        print(f'Stopped run {run_id} with one readable published output.')

    def check_slice(self, data, position):
        """Check the point coordinates and generated scalar from the actual CSV."""
        rows = list(csv.DictReader(data.decode().splitlines()))
        self.assertEqual(len(rows), 21 * 21)
        coordinates = {tuple(float(row[f'Points:{axis}']) for axis in range(3)) for row in rows}
        self.assertEqual(coordinates, {(position, y, z) for y in range(-10, 11) for z in range(-10, 11)})
        values = [float(row['RTData']) for row in rows]
        self.assertTrue(all(math.isfinite(value) for value in values))
        self.assertGreater(max(values) - min(values), 1)
        return sum(values) / len(values)


if __name__ == '__main__':
    unittest.main()
