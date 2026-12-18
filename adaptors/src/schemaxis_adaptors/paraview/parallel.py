# Copyright (C) 2026 David L. F. Gaden.
"""Resolve a local MPI launch from the selected ParaView installation."""
import os
import shutil
import subprocess

from schemaxis_core import Fault

from ..native import identify, version_numbers
from .versions import package_version, release_support


EXPORT_RESTRICTION = ('Use one rank for explicit exports. Parallel CSV can repeat partition boundaries and '
                      'VTK XML may need separate pieces. Scenes and integral tables can use multiple ranks.')


def launcher_version(launcher):
    """Retain the local launcher's own description when it provides one."""
    try:
        result = subprocess.run([launcher, '--version'], capture_output=True, timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    output = (result.stdout or result.stderr).decode(errors='replace').strip()
    return output[:1024] if result.returncode == 0 and output else None


def selection(application, document, ranks, cache):
    """Check the launcher's actual ParaView and rank count unless readiness is disabled."""
    if document.get('exports'):
        raise Fault('UNSUPPORTED_PARALLEL_EXPORT', EXPORT_RESTRICTION, mode='mpi', ranks=ranks)
    script = os.path.join(os.path.dirname(__file__), 'identify_parallel.py')
    supported, problems = {}, []
    candidates = application.candidates()
    for path in candidates:
        folder, name = os.path.split(path)
        launcher = shutil.which(os.path.join(folder, 'mpiexec'))
        batch = shutil.which(os.path.join(folder, 'pvbatch'))
        if name != 'pvpython' or not launcher or not batch:
            continue
        flags = ['-n', str(ranks), batch, *application.flags]
        launch = {'program': launcher, 'flags': flags, 'ranks': ranks}
        if cache is None:
            return launch
        key = launcher, tuple(flags), script
        if key not in cache:
            cache[key] = identify(*key, arguments=(str(ranks),), details=True)
        runtime, error = cache[key]
        version = runtime['version'] if runtime else None
        if version in application.parallel_versions:
            supported.setdefault(version, {**launch, 'runtimeIdentity': runtime})
        else:
            support = release_support(version, 'mpi')
            problems.append({**launch, **support, 'reason': error or support['reason']})
    if supported:
        version = max(supported, key=version_numbers)
        installed = supported[version]
        launcher = installed['program']
        if launcher not in cache:
            cache[launcher] = launcher_version(launcher)
        return {**installed, 'version': version, 'licence': 'not-required',
                'adaptorVersion': package_version(), 'mpiLauncherVersion': cache[launcher],
                'compatibility': {**release_support(version, 'mpi'), 'explicitExports': EXPORT_RESTRICTION}}
    if not problems:
        raise Fault('APPLICATION_NOT_FOUND', f'Set {application.variable} to pvpython in a ParaView installation '
                    'with mpiexec and pvbatch alongside it.', looked=candidates)
    code = 'UNSUPPORTED_APPLICATION_VERSION' if any(row['version'] for row in problems) else 'APPLICATION_INCOMPATIBLE'
    raise Fault(code, f'No supported ParaView installation answered the MPI probe with {ranks} ranks. '
                f'Set {application.variable} to pvpython from an MPI build for {", ".join(application.parallel_versions)}.',
                candidates=problems, supported=list(application.parallel_versions), mode='mpi', ranks=ranks)
