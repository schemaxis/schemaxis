# Copyright (C) 2026 David L. F. Gaden.
"""Resolve a local MPI launch from the selected ParaView installation."""
import os
import shutil

from schemaxis_core import Fault

from ..native import identify, version_numbers


def selection(application, document, ranks, cache):
    """Check the launcher's actual ParaView and rank count unless readiness is disabled."""
    if document.get('exports'):
        raise Fault('UNSUPPORTED_PARALLEL_EXPORT', 'Use one rank for explicit exports. Parallel CSV can repeat '
                    'partition boundaries and VTK XML may need separate pieces. Scenes and integral tables '
                    'can use multiple ranks.')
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
            cache[key] = identify(*key, arguments=(str(ranks),))
        version, error = cache[key]
        if version in application.parallel_versions:
            supported.setdefault(version, launch)
        else:
            problems.append({**launch, 'version': version, 'reason': error or 'unsupported version'})
    if supported:
        version = max(supported, key=version_numbers)
        return {**supported[version], 'version': version, 'licence': 'not-required'}
    if not problems:
        raise Fault('APPLICATION_NOT_FOUND', f'Set {application.variable} to pvpython in a ParaView installation '
                    'with mpiexec and pvbatch alongside it.', looked=candidates)
    code = 'UNSUPPORTED_APPLICATION_VERSION' if any(row['version'] for row in problems) else 'APPLICATION_INCOMPATIBLE'
    raise Fault(code, f'No supported ParaView installation answered the MPI probe with {ranks} ranks. '
                f'Set {application.variable} to pvpython from an MPI build for {", ".join(application.parallel_versions)}.',
                candidates=problems, supported=list(application.parallel_versions))
