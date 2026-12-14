# Copyright (C) 2026 David L. F. Gaden.
"""Per-run execution settings, site capacity and first-state projections."""
from collections import Counter
import math
import os
import shutil

from .documents import load_document
from .faults import Fault

MB = 1 << 20
SWITCHES = ('linkExternalInputs', 'copyOutputs')
SHARED = ('timeoutSeconds', *SWITCHES)
BUDGET = ('maxWorkers', 'cpus', 'memoryMB', 'maxOutputMB', 'maxSeconds', *SHARED)
JOB = ('cpus', 'memoryMB', 'ranks', 'estimatedOutputMB', 'estimatedSeconds', *SHARED)


def budget(settings, location, keys):
    """Validate both manually configured limits and authored stage requirements."""
    if not isinstance(settings, dict) or set(settings) - set(keys):
        raise Fault('INVALID_EXECUTION', f'execution takes {list(keys)}', location)
    for key, value in settings.items():
        if key in SWITCHES:
            if type(value) is not bool:
                raise Fault('INVALID_EXECUTION', f'{key} is true or false', f'{location}/{key}')
            continue
        if type(value) not in (int, float) or value <= 0 or (type(value) is float and not math.isfinite(value)):
            raise Fault('INVALID_EXECUTION', f'{key} is a positive number', f'{location}/{key}')
        if key in ('maxWorkers', 'ranks') and type(value) is float and not value.is_integer():
            raise Fault('INVALID_EXECUTION', f'{key} is a positive integer', f'{location}/{key}')
    return settings


def site_settings():
    """Only an explicit site configuration may supply machine or adaptor defaults."""
    path = os.environ.get('SCHEMAXIS_EXECUTION')
    if not path:
        return {}, {}
    site = load_document(path)
    if (not isinstance(site, dict) or set(site) - {'execution', 'adaptors'}
            or not isinstance(site.get('adaptors', {}), dict)):
        raise Fault('INVALID_EXECUTION', 'Site settings take execution and adaptors by document version.', path)
    defaults = budget(site.get('execution', {}), path + '/execution', BUDGET)
    adaptors = {name: budget(values, f'{path}/adaptors/{name}', JOB)
                for name, values in site.get('adaptors', {}).items()}
    return defaults, adaptors


def cpus():
    """The CPUs available to this process where the host reports affinity."""
    try:
        return len(os.sched_getaffinity(0)) or 1
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def machine_memory():
    """Physical memory, excluding swap, in MiB."""
    try:
        return os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE') // MB
    except (AttributeError, ValueError, OSError):
        return None


def available_memory():
    """A Linux job limit can be smaller than the physical machine."""
    size = machine_memory()
    try:
        with open('/proc/self/cgroup', encoding='ascii') as groups:
            group = next(line.strip()[3:] for line in groups if line.startswith('0::'))
        with open('/sys/fs/cgroup' + group + '/memory.max', encoding='ascii') as handle:
            limit = int(handle.read()) / MB
            return limit if size is None else min(size, limit)
    except (OSError, ValueError, StopIteration):
        pass
    return size


def projection(plan, results=None):
    """Estimate total work by distinct job, using a measured first state where available.
    Seconds are serial work, not a wall-clock prediction. Peak is the largest single job."""
    counts = Counter(job.stage.id for job in plan.jobs.values())
    costs = {}
    for stage in plan.stages:
        settings = stage.execution
        costs[stage.id] = {'outputMB': settings.get('estimatedOutputMB'), 'seconds': settings.get('estimatedSeconds'),
                           'memoryMB': settings.get('memoryMB')}
    if results:
        for stage in plan.stages:
            job = results[plan.job_of[plan.sequence[0], stage.index]]
            peak = job['peakMemoryBytes'] if stage.execution.get('ranks', 1) == 1 else None
            costs[stage.id] = {'outputMB': job['bytesWritten'] / MB, 'seconds': job['seconds'],
                               'memoryMB': None if peak is None else peak / MB}
    totals = {}
    for key in ('outputMB', 'seconds', 'memoryMB'):
        values = [costs[name][key] for name in counts]
        total = None
        if None not in values and not plan.pending:
            total = max(values) if key == 'memoryMB' else sum(counts[name] * costs[name][key] for name in counts)
            if key == 'seconds' and results:
                total += sum(job.get('startSeconds', 0) for job in results.values())
        totals[key] = total
    limits = plan.document.get('execution', {})
    exceeded = {key: {'projected': totals[key], 'limit': limits[limit]}
                for key, limit in [('outputMB', 'maxOutputMB'), ('seconds', 'maxSeconds'), ('memoryMB', 'memoryMB')]
                if totals[key] is not None and limit in limits and totals[key] > limits[limit]}
    return {'basis': 'first-state' if results else 'estimate', 'states': None if plan.pending else plan.states,
            'jobs': None if plan.pending else len(plan.jobs), **totals, 'exceeded': exceeded}


def preflight(plan, folder='.'):
    """Capacity facts and warnings, without treating an unknown estimate as zero."""
    estimates = projection(plan)
    available = {'cpus': cpus(), 'memoryMB': available_memory()}
    target = os.path.abspath(folder)
    while not os.path.exists(target) and os.path.dirname(target) != target:
        target = os.path.dirname(target)
    try:
        free = shutil.disk_usage(target).free / MB
    except OSError:
        free = None
    warnings = [f'Estimated {key} exceeds the requested limit of {row["limit"]}. '
                'The projection will be checked after the first state.' for key, row in estimates['exceeded'].items()]
    for key, amount in available.items():
        requested = max(stage.execution.get(key, 0) for stage in plan.stages)
        if amount is not None and requested > amount:
            warnings.append(f'One job requests {requested} {key}. This host reports {amount} {key}.')
    if free is not None and estimates['outputMB'] is not None and estimates['outputMB'] > free:
        warnings.append('Estimated outputs exceed the free space on the destination volume.')
    available['outputMB'] = free
    return {'available': available, 'budget': {**plan.document['execution'], **plan.budget},
            'projection': estimates}, warnings
