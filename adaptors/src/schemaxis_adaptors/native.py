# Copyright (C) 2026 David L. F. Gaden.
"""Identify a native Python by running the adaptor's fixed, read-only probe in it."""
import os
import re
import signal
import subprocess
import tempfile

from schemaxis_core import Fault


def identify(program, flags, script, timeout=10, *, arguments=()):
    """Return a numeric release reported by the native API, never by a file name."""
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
        versions = re.findall(rb'^SCHEMAXIS_VERSION (\d+\.\d+\.\d+)\r?$', log.read(65536), re.MULTILINE)
        if status or len(versions) != 1:
            return None, f'no unambiguous native API version (exit {status})'
        return versions[0].decode('ascii'), None


def select(application, candidates, cache):
    """Prefer the newest supported installation. An explicit path is the only candidate."""
    found, problems = {}, []
    script = os.path.join(os.path.dirname(application.inside), 'identify.py')
    for path in candidates:
        key = path, tuple(application.flags), script
        if key not in cache:
            cache[key] = identify(*key)
        version, error = cache[key]
        if version in application.supported:
            found.setdefault(version, path)
        else:
            problems.append({'program': path, 'version': version, 'reason': error or 'unsupported version'})
    if not found:
        code = 'UNSUPPORTED_APPLICATION_VERSION' if any(row['version'] for row in problems) else 'APPLICATION_INCOMPATIBLE'
        raise Fault(code, f'No supported {type(application).__name__} installation answered the native probe. '
                    f'Set {application.variable} to a working {application.programs[0]} for '
                    f'{", ".join(application.supported)}.', candidates=problems, supported=list(application.supported))
    version = max(found, key=version_numbers)
    return {'program': found[version], 'version': version, 'licence': 'not-required'}


def version_numbers(version):
    """Sort patch and minor numbers numerically."""
    return tuple(map(int, version.split('.')))
