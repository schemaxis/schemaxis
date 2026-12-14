# Copyright (C) 2026 David L. F. Gaden.
"""Layer 4, trusted local stdio access to core checking, execution and published outputs."""

import argparse
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
from threading import Lock
from typing import Any, Literal
from uuid import UUID, uuid4

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from schemaxis_core import Fault, Session, assess as core_assess, plan as core_plan

from .catalogue import describe_operation, describe_workflow, find_operation

MAX_READ = 65536
TERMINAL = ('complete', 'failed', 'stopped')
log = logging.getLogger(__name__)


class RunRecordError(ToolError):
    """A run record exists but cannot be read."""


def check(template: dict, parameters: dict | None = None, readiness: bool = True,
          details: bool = False) -> dict[str, Any]:
    """Check this workflow. Include application, licence and resource facts when details is true."""
    report = core_assess(template, parameters, readiness)
    result = {'ok': not report['problems'], 'faults': report['problems']}
    if report['warnings']:
        result['warnings'] = report['warnings']
    if details:
        result.update({key: report[key] for key in ('applications', 'resources', 'states')})
    return result


def plan(template: dict, parameters: dict | None = None) -> dict[str, Any]:
    """Return the checked execution plan, including states and job dependencies."""
    try:
        return {'plan': core_plan(template, parameters).to_dict()}
    except Fault as fault:
        return {'fault': fault.to_dict()}


def active_job_ids(record: dict) -> list[str] | None:
    """Read optional in-flight plan IDs from a core run record."""
    if record.get('version') != 'schemaxis.run/1':
        return None
    active, plan, finished = record.get('activeJobs'), record.get('plan'), record.get('jobs')
    if not isinstance(active, list) or not isinstance(plan, dict) or not isinstance(finished, dict):
        return None
    if record.get('status') in TERMINAL and active:
        return None
    jobs = plan.get('jobs')
    if not isinstance(jobs, list) or not all(isinstance(job, dict) and
                                            isinstance(job.get('id'), str) for job in jobs):
        return None
    planned = {job['id'] for job in jobs}
    if (all(isinstance(identity, str) and identity and identity in planned and identity not in finished
            for identity in active) and len(set(active)) == len(active)):
        return active
    return None


class Runs:
    """Own background runs in one core session and read their published records."""

    def __init__(self, root, base, max_runs=1):
        self.root = root
        self.base = base
        self.max_runs = max_runs
        self.session = Session()
        self.worker = ThreadPoolExecutor(max_workers=max_runs)
        self.lock = Lock()
        self.active = {}
        self.failures = {}
        self.closed = False

    def run(self, template: dict, parameters: dict | None = None, readiness: bool = True) -> dict[str, Any]:
        """Start a background execution and return its run ID."""
        with self.lock:
            if self.closed:
                raise ToolError('The server is shutting down.')
            for previous, (_, future) in list(self.active.items()):
                if future.done():
                    del self.active[previous]
                    if fault := future.result():
                        self.failures[previous] = fault
            if len(self.active) >= self.max_runs:
                if self.max_runs == 1:
                    raise ToolError('A run is active. Watch or stop it before starting another.')
                raise ToolError(f'All {self.max_runs} run slots are occupied. Watch or stop a run before starting another.')
            run_id = uuid4().hex
            handle = self.session.new_run()
            self.active[run_id] = handle, None
            try:
                future = self.worker.submit(self.execute, handle, run_id, template, parameters, readiness)
            except RuntimeError:
                del self.active[run_id]
                raise
            self.active[run_id] = handle, future
        return {'run_id': run_id}

    def execute(self, handle, run_id, template, parameters, readiness):
        """Execute one handle and capture faults for which the record may be absent."""
        try:
            handle.run(template, parameters, self.root / run_id, readiness, self.base)
        except Fault as fault:
            return fault.to_dict()
        except Exception as error:
            log.exception('Run %s could not finish', run_id)
            return {'code': 'RUN_ERROR', 'message': str(error), 'location': '', 'observed': {}}

    def run_status(self, run_id: str) -> dict[str, Any]:
        """Read the core record's status, timestamp, progress and fault.
        Before a record exists the server reports starting. When serverFault is present,
        status and fault report a failure observed by the server and recordStatus gives
        the core's last status when available."""
        with self.lock:
            active = self.active.get(run_id)
            fault = self.failures.get(run_id)
            if active and active[1].done():
                fault = active[1].result()
            record = self.record(run_id)
        status = {key: record[key] for key in ('status', 'written', 'summary', 'fault') if key in record}
        if status.get('status') in TERMINAL or (status.get('status') == 'running' and not fault):
            ids = active_job_ids(record)
            if ids is not None:
                status['activeJobs'] = ids
        if status.get('status') in TERMINAL:
            return {'run_id': run_id, **status, 'completedJobs': len(record['jobs'])}
        if not active and not record and not fault:
            raise ToolError(f'Unknown run {run_id}')
        if fault:
            if record:
                status['recordStatus'] = record['status']
            status.update(status='failed', fault=fault, serverFault=fault)
        return {'run_id': run_id, 'status': 'starting', **status,
                'completedJobs': len(record.get('jobs', {}))}

    def stop_run(self, run_id: str) -> dict[str, Any]:
        """Request cancellation. Poll run_status to confirm the final outcome.
        An unreadable record gives a null status and a recordError message."""
        with self.lock:
            active = self.active.get(run_id)
            requested = active is not None and not active[1].done()
            if requested:
                active[0].stop()
        try:
            return {'requested': requested, 'status': self.run_status(run_id)['status']}
        except RunRecordError as error:
            message = str(error)
        except (KeyError, TypeError, AttributeError):
            message = f'Could not read the status in the record for run {run_id}.'
        return {'requested': requested, 'status': None, 'recordError': message}

    def list_outputs(self, run_id: str) -> dict[str, Any]:
        """List record-published output IDs, states, hashes and metadata companions."""
        record = self.record(run_id)
        if not record:
            self.run_status(run_id)
        outputs = {}
        for job in record.get('jobs', {}).values():
            for name, output in job['outputs'].items():
                path = output['published']
                outputs[path] = {'id': path, 'name': name, 'stage': job['stage'], 'states': job['states'],
                                 'sha256': output['sha256'], 'metadata': output.get('metadata')}
        return {'outputs': list(outputs.values())}

    def read_output(self, run_id: str, output_id: str, offset: int = 0, length: int = MAX_READ,
                    member: str | None = None, encoding: Literal['base64', 'utf-8'] = 'base64') -> dict[str, Any]:
        """Read a listed output or metadata. Choose utf-8 for plain text such as CSV or JSON.
        Offset and length are bytes. Use next_offset to continue. A UTF-8 page may extend by up to
        three bytes to finish a character. Use member for a directory output."""
        if offset < 0 or not 1 <= length <= MAX_READ:
            raise ToolError(f'Use a nonnegative offset and a length from 1 to {MAX_READ}.')
        if not any(output_id in (output['id'], output['metadata'])
                   for output in self.list_outputs(run_id)['outputs']):
            raise ToolError('Use an output or metadata ID returned by list_outputs.')
        path = (self.root / run_id / output_id).resolve()
        if member is not None:
            if not path.is_dir():
                raise ToolError('Only a directory output takes a member.')
            within = (path / member).resolve()
            if not within.is_relative_to(path):
                raise ToolError('Member is outside the directory output.')
            path = within
        if not path.is_file():
            raise ToolError('Select a published file or provide a file member of a directory output.')
        with path.open('rb') as handle:
            handle.seek(offset)
            data = handle.read(length + (4 if encoding == 'utf-8' else 1))
        end = min(length, len(data))
        if encoding == 'utf-8':
            while end < len(data) and data[end] & 0xC0 == 0x80:
                end += 1
            try:
                content = data[:end].decode('utf-8')
            except UnicodeDecodeError:
                raise ToolError('Use a UTF-8 character boundary for offset, or read the bytes as base64.') from None
        else:
            content = b64encode(data[:end]).decode('ascii')
        return {'encoding': encoding, 'data': content, 'offset': offset,
                'next_offset': offset + end if end < len(data) else None}

    def record(self, run_id):
        """Read the atomically published core record, or return an empty view while it is absent."""
        try:
            valid = UUID(run_id).hex == run_id
        except ValueError:
            valid = False
        if not valid:
            raise ToolError('Use the run ID returned by run.')
        try:
            with (self.root / run_id / 'run.json').open(encoding='utf-8') as handle:
                record = json.load(handle)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            raise RunRecordError(f'Could not read the record for run {run_id}: {error}') from None
        if not isinstance(record, dict):
            raise RunRecordError(f'Could not read the record for run {run_id}: expected a JSON object.')
        return record

    def close(self):
        """Cancel owned work, wait for the executor, then release idle applications."""
        with self.lock:
            self.closed = True
            for handle, future in self.active.values():
                if not future.done():
                    handle.stop()
        self.worker.shutdown()
        self.session.close()


def main():
    """Launch the trusted local stdio server with an operator-selected run root."""
    parser = argparse.ArgumentParser(description='Schemaxis MCP for trusted local stdio clients')
    parser.add_argument('--runs', type=Path, required=True, help='directory where run folders are created')
    parser.add_argument('--base', type=Path, default=Path.cwd(), help='base for relative workflow inputs')
    parser.add_argument('--max-runs', type=int, default=1,
                        help='maximum concurrent runs (default: 1); each run has its own execution budgets')
    arguments = parser.parse_args()
    if arguments.max_runs < 1:
        parser.error('--max-runs must be positive')
    runs = Runs(arguments.runs.resolve(), arguments.base.resolve(), arguments.max_runs)
    server = MCPServer('schemaxis', instructions='Discover operations and author workflows with '
                       'describe_workflow, find_operation and describe_operation. Check before running, '
                       'then watch the run and read its published outputs.')
    for tool in (describe_workflow, find_operation, describe_operation, check, plan, runs.run,
                 runs.run_status, runs.stop_run, runs.list_outputs, runs.read_output):
        server.tool(structured_output=True)(tool)
    try:
        server.run(transport='stdio')
    finally:
        runs.close()
