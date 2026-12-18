# Copyright (C) 2026 David L. F. Gaden.
"""Layer 2, applications kept open (design 5.8). A worker is one running application
with the core's loop in it. Starting it, talking to it and closing it happen here, so
no adaptor contains process code.
"""
from contextlib import suppress
import json
import os
import select
import signal
import subprocess
import time

LOOP = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'loop.py')
SHUTDOWN_GRACE = 1.0  # seconds for a live worker to exit after EOF


def interrupt(process):
    """End an active job, including its process group on POSIX hosts."""
    if process.returncode is None:
        with suppress(ProcessLookupError):
            if hasattr(os, 'killpg'):
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()


def channels(read, write, inside, environment=None):
    """Pass only the two ends used by the child, as descriptors or Windows handles."""
    if os.name == 'nt':
        import msvcrt
        read, write = msvcrt.get_osfhandle(read), msvcrt.get_osfhandle(write)
        info = subprocess.STARTUPINFO()
        info.lpAttributeList = {'handle_list': [read, write]}
        for handle in (read, write):
            os.set_handle_inheritable(handle, True)
        options = {'startupinfo': info}
    else:
        options = {'pass_fds': (read, write)}
    return dict(options, env={**os.environ, **(environment or {}), 'SCHEMAXIS_WORKER': f'{read},{write},{inside}'})


class WorkerFailure(Exception):
    """The application could not do a job, or is no longer there."""


class Worker:
    """Start one application. For interruptible startup, register it before calling ready()."""

    def __init__(self, argv, inside, log, *, interruptible=False, environment=None):
        self._began = time.monotonic()
        self._interruptible = interruptible
        self.name = os.path.basename(argv[0])
        self.jobs = 0           # jobs applied since the application started
        self.released = False   # it has let go of what it can make again, and done no job since
        self.log = open(log, 'ab')
        down, up = os.pipe(), os.pipe()
        try:
            self.process = subprocess.Popen([*argv, LOOP], **channels(down[0], up[1], inside, environment),
                                            stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log,
                                            start_new_session=True)
        except OSError as problem:
            os.close(down[1])
            os.close(up[0])
            self.log.close()
            raise WorkerFailure(f'{argv[0]} could not be started: {problem}') from None
        finally:
            os.close(down[0])
            os.close(up[1])
        self.send, self.receive = os.fdopen(down[1], 'w', encoding='utf-8'), os.fdopen(up[0], 'r', encoding='utf-8')
        self.memory = 0
        if not interruptible:
            try:
                self.ready()
            except WorkerFailure:
                self.close()
                raise

    def ready(self):
        """Read the first reply, after a caller has had a chance to register the process."""
        self.memory = self.answer()['memoryBytes']
        self.seconds = time.monotonic() - self._began

    def interrupt(self):
        """Interrupt this worker and its child processes, including a blocked first reply."""
        interrupt(self.process)

    def _disconnected(self):
        """Keep an interruptible worker's leader unreaped while a child may still hold its pipes."""
        if self._interruptible:
            return WorkerFailure(f'{self.name} closed its worker channel')
        return WorkerFailure(f'{self.name} ended with exit code {self.process.wait()}')

    def answer(self):
        line = self.receive.readline()
        if not line:
            raise self._disconnected()
        reply = json.loads(line)
        if 'error' in reply:
            raise WorkerFailure(reply['error'])
        return reply

    def apply(self, document, folder, inputs, base, reused=()):
        """Have the application do one job, in `base`, where the document's own paths start;
        returns what the job cost."""
        request = {'document': document, 'folder': folder, 'inputs': inputs, 'base': base}
        if reused:
            request['reused'] = reused
        return self.request(request)

    def bounds(self, document, node, inputs, base):
        """Inspect one node in a dedicated live worker without creating job outputs."""
        return self.request({'document': document, 'node': node, 'inputs': inputs, 'base': base})['result']

    def request(self, payload):
        """Send one job or live query and record its memory use."""
        try:
            self.send.write(json.dumps(payload) + '\n')
            self.send.flush()
        except OSError:
            raise self._disconnected() from None
        reply = self.answer()
        self.jobs, self.released = self.jobs + 1, False
        self.memory = reply['memoryBytes']
        return reply

    def release(self):
        """Have the idle application let go of what it can make again and stay open; returns
        the bytes that gave back. If it cannot answer, the next job finds that out."""
        before = self.memory
        if not self.released:
            self.released = True
            try:
                self.send.write('"release"\n')
                self.send.flush()
                self.memory = self.answer()['memoryBytes']
            except (OSError, WorkerFailure):
                pass
        return max(before - self.memory, 0)

    def _finish_group(self):
        """After EOF, let the protocol writer and launcher exit. Retain the group ID until cleanup."""
        if self.process.returncode is not None:
            return
        if not hasattr(os, 'waitid') or not hasattr(select, 'poll'):
            try:
                self.process.wait(timeout=SHUTDOWN_GRACE)
            except subprocess.TimeoutExpired:
                self.interrupt()
            return
        end = time.monotonic() + SHUTDOWN_GRACE
        replies = select.poll()
        replies.register(self.receive, select.POLLHUP)
        if replies.poll(int(SHUTDOWN_GRACE * 1000)):
            while time.monotonic() < end:
                try:
                    exited = os.waitid(os.P_PID, self.process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                except ChildProcessError:
                    return
                if exited:
                    break
                time.sleep(0.01)
        self.interrupt()

    def close(self):
        with suppress(OSError):
            self.send.close()
        if self._interruptible:
            self._finish_group()
        with suppress(OSError):
            self.receive.close()
        self.process.wait()
        self.log.close()
