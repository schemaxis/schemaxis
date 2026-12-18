# Copyright (C) 2026 David L. F. Gaden.
"""Identify a native Python by running the adaptor's fixed, read-only probe in it."""
import os
import re
import signal
import subprocess
import tempfile

from schemaxis_core import Fault


def identify(program, flags, script, timeout=10, *, arguments=(), details=False):
    """Return a native release or its version and optional build, plus a probe error."""
    with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryFile() as log:
        try:
            child = subprocess.Popen([program, *flags, script, *arguments], cwd=folder, start_new_session=True,
                                     stdin=subprocess.DEVNULL, stdout=log, stderr=log)
            try:
                status = child.wait(timeout)
            except subprocess.TimeoutExpired:
                if hasattr(os, 'killpg'):
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    child.kill()
                child.wait()
                return None, 'version probe timed out'
        except OSError as error:
            return None, str(error)
        log.seek(0)
        output = log.read(65536)
        versions = re.findall(rb'^SCHEMAXIS_VERSION (\d+\.\d+\.\d+)\r?$', output, re.MULTILINE)
        if status or len(versions) != 1:
            return None, f'no unambiguous native API version (exit {status})'
        version = versions[0].decode('ascii')
        if not details:
            return version, None
        build = re.findall(rb'^SCHEMAXIS_BUILD ([^\r\n]+)\r?$', output, re.MULTILINE)
        return {'version': version, **({'build': build[0].decode(errors='replace')} if len(build) == 1 else {})}, None


def select(application, candidates, cache, *, details=False):
    """Prefer the newest supported installation. An explicit path is the only candidate."""
    found, problems = {}, []
    script = os.path.join(os.path.dirname(application.inside), 'identify.py')
    for path in candidates:
        probe = path, tuple(application.flags), script
        key = (*probe, details) if details else probe
        if key not in cache:
            cache[key] = identify(*probe, details=True) if details else identify(*probe)
        runtime, error = cache[key]
        version = runtime['version'] if details and runtime else runtime
        if version in application.supported:
            found.setdefault(version, {'program': path, **({'runtimeIdentity': runtime} if details else {})})
        else:
            problems.append({'program': path, 'version': version, 'reason': error or 'unsupported version'})
    if not found:
        code = 'UNSUPPORTED_APPLICATION_VERSION' if any(row['version'] for row in problems) else 'APPLICATION_INCOMPATIBLE'
        raise Fault(code, f'No supported {type(application).__name__} installation answered the native probe. '
                    f'Set {application.variable} to a working {application.programs[0]} for '
                    f'{", ".join(application.supported)}.', candidates=problems, supported=list(application.supported))
    version = max(found, key=version_numbers)
    return {**found[version], 'version': version, 'licence': 'not-required'}


def version_numbers(version):
    """Sort patch and minor numbers numerically."""
    return tuple(map(int, version.split('.')))
