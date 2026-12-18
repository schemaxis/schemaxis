# Copyright (C) 2026 David L F Gaden
"""Run trusted argument arrays with shared cancellation, resource and log ownership."""
import hashlib
import os
from pathlib import Path
import sys
from schemaxis.core.runners import Interpreter
from .artifacts import atomic_json
from .configuration import library_directories, native_environment
from .dispatch import SubprocessRunner

_LIBRARY_PATH = 'SCHEMAXIS_NATIVE_LIBRARY_PATH'


def isolated_environment_source(expression, *, library_aware):
    """Allow explicitly configured directories in a launcher's clean environment."""
    if not library_aware:
        return expression
    return (f'dict({expression}, **({{"LD_LIBRARY_PATH": os.environ[{_LIBRARY_PATH!r}]}} '
            f'if os.environ.get({_LIBRARY_PATH!r}) else {{}}))')


def matches_isolated_launcher(source, launcher, *args):
    """Verify either exact launcher format, regardless of current workspace settings."""
    return source == launcher(*args) or source == launcher(*args, library_aware=True)


def write_isolated_launcher(path, launcher, *args, encoding=None):
    """Retain the exact launcher for the current native configuration."""
    path.write_text(launcher(*args, library_aware=bool(library_directories())), encoding=encoding)


def execute(command, directory, stage, timeout, environment=None, *, isolated=False):
    """Dispatch a native command or an application-owned clean-environment launcher."""
    from .errors import fail
    if timeout <= 0:
        fail('RUNNER_TIMED_OUT', 'native job exhausted its total timeout', stage)
    directory = Path(directory)
    child_overrides = dict(environment or {})
    directories = library_directories()
    if isolated:
        child_overrides[_LIBRARY_PATH] = os.pathsep.join(directories)
    elif directories:
        child_overrides['LD_LIBRARY_PATH'] = native_environment(overrides=environment)['LD_LIBRARY_PATH']
    source = ('import os\n' + f'os.chdir({str(directory)!r})\n'
              + f'command = {list(map(str, command))!r}\n'
              + 'os.execvpe(command[0], command, os.environ)\n')
    workspace = directory/'.dispatch'/stage
    script = workspace/('replay-'+hashlib.sha256(source.encode()).hexdigest()[:16]+'.py')
    runner = SubprocessRunner(Interpreter('native', sys.executable), workspace,
                              timeout=timeout, environment=child_overrides)
    try:
        report = runner(source)
        atomic_json(directory/(stage+'-submission.json'), {**report.to_dict(), 'nativeCommand': list(map(str, command))})
    finally:
        for suffix, target in (('.stdout.log', '.stdout'), ('.stderr.log', '.stderr')):
            path = script.with_suffix(suffix)
            if path.is_file():
                (directory/(stage+target)).write_bytes(path.read_bytes())
    return report
