# Copyright (C) 2026 David L. F. Gaden.
"""Studio's explicit release and page ownership while a native bounds request waits."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

from schemaxis_core import Fault
from schemaxis_studio.live import LiveBounds


class HeldBounds:
    """Stand-in for one activation of the core session."""

    def __init__(self):
        self.entered = Event()
        self.closed = Event()

    def bounds(self, *args, **kwargs):
        self.entered.set()
        if not self.closed.wait(3):
            raise AssertionError('Studio did not release the held request')
        raise Fault('LIVE_DATA_CANCELLED', 'Bounds request cancelled')

    def close(self):
        self.closed.set()


class ReleaseTests(unittest.TestCase):
    def test_close_and_release_retire_only_their_activation(self):
        request = {'text': '{"version":"schemaxis/1","nodes":[]}', 'path': str(Path.cwd() / 'draft.json'),
                   'stage': 'document', 'node': 'cut', 'page': 'page', 'owner': 'first', 'order': 1}
        with patch('schemaxis_studio.live.LiveData', HeldBounds), ThreadPoolExecutor(2) as pool:
            studio = LiveBounds()
            first = studio._live
            load = pool.submit(studio.request, 'bounds', request)
            self.assertTrue(first.entered.wait(1))
            self.assertEqual(studio.request('release', {**request, 'order': 2}), {})
            self.assertEqual(load.result(1)['problem']['code'], 'LIVE_DATA_CANCELLED')
            self.assertTrue(first.closed.is_set())
            second = studio._live
            load = pool.submit(studio.request, 'bounds', {**request, 'owner': 'second', 'order': 3})
            self.assertTrue(second.entered.wait(1))
            self.assertEqual(studio.request('release', {**request, 'order': 4}), {})
            self.assertFalse(second.closed.is_set())
            studio.close()
            self.assertEqual(load.result(1)['problem']['code'], 'LIVE_DATA_CANCELLED')
            self.assertEqual(studio.request('bounds', {**request, 'order': 5})['problem']['code'],
                             'LIVE_DATA_STALE')
