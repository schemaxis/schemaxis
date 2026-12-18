# Copyright (C) 2026 David L. F. Gaden
"""Batch worker ownership for a Studio workspace. Each run has its own stop handle."""
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
from pathlib import Path
import shutil
import tempfile
import threading

from .dispatch import cancellation_token, remaining_timeout, resources, thread_environment
from .errors import fail

_owner = ContextVar('studio_scheduler', default=None)


@contextmanager
def batch_context(owner):
    """Expose the current Studio's scheduler to native adaptor calls in this job."""
    token = _owner.set(owner)
    try:
        yield
    finally:
        _owner.reset(token)


def current():
    """Return the workspace scheduler, or None for isolated native calls."""
    return _owner.get()


def _cancel(handle, token, done):
    """Forward a cancellation to this run only, including cancellation before dispatch."""
    while not done.wait(0.1):
        if token.is_set():
            handle.stop()
            return


class BatchScheduler:
    """Own the private runtime snapshot and reusable application processes until close."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sessions = {}
        self._active = 0

    @contextmanager
    def _session(self, adaptor, interpreter, snapshot, digest, allocation):
        """Use a trusted worker beside its matching archive, never code from the input."""
        from schemaxis_core import Session
        environment = thread_environment(interpreter.kind, allocation)
        key = (adaptor.version, interpreter.executable, interpreter.version, digest, tuple(sorted(environment.items())))
        with self._lock:
            if key not in self._sessions:
                if not self._active:
                    self.close()
                with ExitStack() as stack:
                    root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='schemaxis-workers-')))
                    (root/'runtime.zip').write_bytes(snapshot)
                    adaptor.inside = shutil.copyfile(adaptor.inside, str(root/'inside.py'))
                    session = Session(adaptors={adaptor.version: adaptor}, worker_environment=environment)
                    stack.callback(session.close)
                    self._sessions[key] = session, stack.pop_all()
            self._active += 1
        try:
            yield self._sessions[key][0]
        finally:
            with self._lock:
                self._active -= 1
                if not self._active:
                    for other in list(self._sessions):
                        if other != key:
                            self._sessions.pop(other)[1].close()

    def submit(self, adaptor, interpreter, snapshot, digest, document, directory, timeout):
        """Submit one prepared input. Keep the original adaptor responsible for its visits."""
        allocation = resources()
        with self._session(adaptor, interpreter, snapshot, digest, allocation) as session:
            return self._run(session, document, directory, timeout, allocation)

    @staticmethod
    def _run(session, document, directory, timeout, allocation):
        """Give the core the remaining deadline and the outer workflow's reservation."""
        from schemaxis_core import Fault
        stage = {'id': 'studio', 'document': document,
                 'execution': {'timeoutSeconds': remaining_timeout(timeout)}}
        for key in ('cpus', 'memoryMB'):
            if key in allocation:
                stage['execution'][key] = allocation[key]
        workflow = {'version': 'schemaxis.workflow/2', 'stages': [stage]}
        handle = session.new_run()
        token, done = cancellation_token(), threading.Event()
        if token is not None:
            relay = threading.Thread(target=_cancel, args=(handle, token, done), daemon=True)
            relay.start()
        try:
            result = handle.run(workflow, folder=directory)
        except Fault as error:
            code = 'RUNNER_CANCELLED' if error.code == 'RUN_STOPPED' else error.code
            fail(code, error.message, error.location or '$', detail=error.observed)
        finally:
            done.set()
            if token is not None:
                relay.join(1)
        remaining_timeout(timeout)
        return result

    def close(self):
        """Close all native workers before removing their private code and archives."""
        while self._sessions:
            _, (_, stack) = self._sessions.popitem()
            stack.close()
