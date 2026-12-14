# Copyright (C) 2026 David L. F. Gaden.
"""The live bounds contract and the lifetime of its worker."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import signal
import socket
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest import mock

from schemaxis_core import Adaptor, Fault, LiveData


class Inspectable(Adaptor):
    version = 'test.inspect/1'
    inside = str(Path(__file__).with_name('inside_fake.py'))

    def locate(self, document):
        return {'program': sys.executable}

    def live_nodes(self, document, location):
        return ['body']

    def bounds_document(self, document, location, node, read):
        return {'scale': read(location + '/scale'), 'fail': document.get('fail', False)}


class LiveInspection(unittest.TestCase):
    def test_release_interrupts_startup_and_close_interrupts_a_request(self):
        template = {'version': 'schemaxis.workflow/2', 'stages': [
            {'id': 'a', 'document': {'version': Inspectable.version, 'scale': 1}}]}
        for gate in ('startup', 'launcher', 'bounds'):
            with self.subTest(gate=gate), TemporaryDirectory() as folder:
                inside = Path(folder) / 'inside.py'
                startup = {'bounds': '', 'startup': 'gate()\n', 'launcher': """
leader = os.getpid()
if os.fork():
    os._exit(0)
end = time.monotonic() + 3
while os.getppid() == leader:
    if time.monotonic() >= end:
        raise TimeoutError('launcher did not exit')
    time.sleep(.001)
gate()
"""}[gate]
                inside.write_text("""from pathlib import Path
import os, signal, time
root = Path(__file__).parent
def gate():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    (root/'ready').write_text(str(os.getpgrp()))
    end = time.monotonic() + 8
    while not (root/'go').is_file() and time.monotonic() < end:
        time.sleep(.01)
def bounds(document, inputs, node):
    gate()
    return {'time': 0}
""" + startup)
                adaptor = Inspectable()
                adaptor.inside = str(inside)
                with mock.patch('schemaxis_core.live.installed', return_value={adaptor.version: adaptor}), \
                        LiveData() as live, ThreadPoolExecutor(2) as pool:
                    pending = pool.submit(live.bounds, template, 'a', 'body')
                    ready = Path(folder) / 'ready'
                    end = time.monotonic() + 3
                    while not ready.exists() or not ready.read_text():
                        if pending.done():
                            self.fail(pending.result())
                        self.assertLess(time.monotonic(), end)
                        time.sleep(.01)
                    pid = int(ready.read_text())
                    try:
                        pool.submit(live.close if gate == 'bounds' else live.release).result(2)
                        with self.assertRaisesRegex(Fault, 'LIVE_DATA_CANCELLED'):
                            pending.result(2)
                        with self.assertRaises(ProcessLookupError):
                            os.kill(pid, 0)
                        self.assertEqual(live.memory_bytes, 0)
                    finally:
                        (Path(folder) / 'go').touch()
                    if gate != 'bounds':
                        self.assertEqual(live.bounds(template, 'a', 'body')['time'], 0)
                    else:
                        live.release()
                        with self.assertRaisesRegex(Fault, 'LIVE_DATA_CANCELLED'):
                            live.bounds(template, 'a', 'body')

    def test_close_during_preparation_prevents_launch_and_preserves_another_worker(self):
        template = {'version': 'schemaxis.workflow/2', 'stages': [
            {'id': 'a', 'document': {'version': Inspectable.version, 'scale': 1}}]}
        entered, resume = threading.Event(), threading.Event()
        adaptor = Inspectable()
        resolve = adaptor.bounds_document

        def delayed(*args):
            entered.set()
            self.assertTrue(resume.wait(3))
            return resolve(*args)

        with mock.patch('schemaxis_core.live.installed', return_value={adaptor.version: adaptor}), \
                LiveData() as other, LiveData() as live, ThreadPoolExecutor(1) as pool:
            self.assertEqual(other.bounds(template, 'a', 'body')['made'], ['body'])
            with mock.patch.object(adaptor, 'bounds_document', side_effect=delayed), \
                    mock.patch('subprocess.Popen', side_effect=AssertionError('worker started after close')):
                pending = pool.submit(live.bounds, template, 'a', 'body')
                try:
                    self.assertTrue(entered.wait(3))
                    live.close()
                finally:
                    resume.set()
                with self.assertRaisesRegex(Fault, 'LIVE_DATA_CANCELLED'):
                    pending.result(3)
            self.assertEqual(other.bounds(template, 'a', 'body')['made'], [])

    def test_unsupported_document(self):
        template = {'version': 'schemaxis.workflow/2', 'stages': [
            {'id': 'a', 'document': {'version': 'schemaxis.command/1', 'command': ['false']}}]}
        with LiveData() as live, mock.patch('subprocess.Popen', side_effect=AssertionError('application started')):
            with self.assertRaisesRegex(Fault, 'LIVE_DATA_UNSUPPORTED'):
                live.nodes(template, 'a')
            with self.assertRaisesRegex(Fault, 'LIVE_DATA_UNSUPPORTED'):
                live.bounds(template, 'a', 'body')
            with self.assertRaisesRegex(Fault, 'LIVE_DATA_UNSUPPORTED'):
                live.inspect(template, 'a', 'body')

    @mock.patch('schemaxis_core.live.installed', return_value={Inspectable.version: Inspectable()})
    def test_stalled_idle_worker_is_interrupted_after_eof(self, available):
        template = {'version': 'schemaxis.workflow/2', 'stages': [
            {'id': 'a', 'document': {'version': Inspectable.version, 'scale': 1}}]}
        with LiveData() as live, ThreadPoolExecutor(1) as pool:
            live.bounds(template, 'a', 'body')
            process = live._worker.process
            os.kill(process.pid, signal.SIGSTOP)
            try:
                pool.submit(live.release).result(3)
                self.assertEqual(process.returncode, -signal.SIGKILL)
            finally:
                if process.returncode is None:
                    os.kill(process.pid, signal.SIGCONT)

    def test_graceful_leader_exit_cleans_up_surviving_group_member(self):
        template = {'version': 'schemaxis.workflow/2', 'stages': [
            {'id': 'a', 'document': {'version': Inspectable.version, 'scale': 1}}]}
        with TemporaryDirectory() as folder, socket.socket(socket.AF_UNIX) as listener:
            path = str(Path(folder) / 'socket')
            listener.bind(path)
            listener.listen()
            listener.settimeout(3)
            inside = Path(folder) / 'inside.py'
            inside.write_text("""import subprocess, sys
def bounds(document, inputs, node):
    subprocess.Popen([sys.executable, '-c', '''import socket, sys, time
s = socket.socket(socket.AF_UNIX)
s.connect(sys.argv[1])
time.sleep(6)
''', 'socket'])
    return {'time': 0}
""")
            adaptor = Inspectable()
            adaptor.inside = str(inside)
            with mock.patch('schemaxis_core.live.installed', return_value={adaptor.version: adaptor}), LiveData() as live:
                live.bounds(template, 'a', 'body', base=folder)
                process = live._worker.process
                with listener.accept()[0] as child:
                    child.settimeout(2)
                    live.release()
                    self.assertEqual(process.returncode, 0)
                    self.assertEqual(child.recv(1), b'')

    @mock.patch('schemaxis_core.live.installed', return_value={Inspectable.version: Inspectable()})
    def test_failed_request_discards_the_worker_but_a_typing_fault_preserves_it(self, available):
        document = {'version': Inspectable.version, 'scale': {'$expr': 'width'}}
        template = {'version': 'schemaxis.workflow/2', 'settings': {'width': 3},
                    'stages': [{'id': 'a', 'document': document}]}
        parameters = {'version': 'schemaxis.parameters/1', 'settings': {'width': 'three'}}
        with LiveData() as live:
            self.assertEqual(live.nodes(template, 'a'), ['body'])
            self.assertEqual(live.bounds(template, 'a', 'body')['bounds']['max'], [3] * 3)
            with self.assertRaisesRegex(Fault, 'PARAMETER_TYPE'):
                live.bounds(template, 'a', 'body', parameters=parameters)
            self.assertEqual(live.bounds(template, 'a', 'body')['made'], [])
            failed = live._worker.process
            document['fail'] = True
            with self.assertRaisesRegex(Fault, 'LIVE_DATA_FAILED.*'):
                live.bounds(template, 'a', 'body')
            self.assertEqual(live.memory_bytes, 0)
            self.assertEqual(failed.returncode, 0)
            document['fail'] = False
            self.assertEqual(live.bounds(template, 'a', 'body')['made'], ['body'])
            released = live._worker.process
            live.release()
            self.assertEqual(released.returncode, 0)
            live.bounds(template, 'a', 'body')
            exited = live._worker.process
        self.assertEqual(live.memory_bytes, 0)
        self.assertEqual(exited.returncode, 0)
