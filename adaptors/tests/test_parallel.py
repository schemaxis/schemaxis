# Copyright (C) 2026 David L. F. Gaden.
"""ParaView's local MPI selection uses one installation and the requested rank count."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from schemaxis_core import Fault
from schemaxis_adaptors.paraview import ParaView, parallel


def installation(folder):
    """Create a set of executable paths for host-only discovery checks."""
    folder.mkdir()
    for name in ('pvpython', 'pvbatch', 'mpiexec'):
        (folder / name).touch(mode=0o755)
    return folder


@unittest.skipUnless(os.name == 'posix', 'Local MPI uses POSIX executable paths')
class ParallelSelection(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.app = ParaView()
        self.first = installation(Path(scratch.name) / 'first')
        self.chosen = installation(Path(scratch.name) / 'chosen')
        environment = mock.patch.dict(os.environ, {'PATH': str(self.first),
                                                   self.app.variable: str(self.chosen / 'pvpython')})
        environment.start()
        self.addCleanup(environment.stop)

    @mock.patch.object(parallel, 'launcher_version', return_value='test MPI launcher')
    @mock.patch.object(parallel, 'identify', return_value=({'version': '5.13.3', 'build': 'test build'}, None))
    def test_probe_matches_launch_and_cache_distinguishes_rank_counts(self, identify, launcher_version):
        cache = {}
        for ranks in (2, 2, 3):
            launch = parallel.selection(self.app, {}, ranks, cache)
            flags = ['-n', str(ranks), str(self.chosen / 'pvbatch'), '--force-offscreen-rendering']
            self.assertEqual(launch['program'], str(self.chosen / 'mpiexec'))
            self.assertEqual(launch['flags'], flags)
            self.assertEqual(launch['ranks'], ranks)
            self.assertEqual(launch['version'], '5.13.3')
            self.assertEqual(launch['licence'], 'not-required')
            self.assertEqual(launch['runtimeIdentity']['build'], 'test build')
            self.assertEqual(launch['compatibility']['status'], 'compatible')
            self.assertEqual(launch['mpiLauncherVersion'], 'test MPI launcher')
            identify.assert_called_with(launch['program'], tuple(flags),
                                        str(Path(parallel.__file__).with_name('identify_parallel.py')),
                                        arguments=(str(ranks),), details=True)
        self.assertEqual(identify.call_count, 2)
        launcher_version.assert_called_once_with(str(self.chosen / 'mpiexec'))

    @mock.patch.object(parallel, 'identify', side_effect=AssertionError('unexpected probe'))
    def test_opt_out_resolves_only_and_never_borrows_an_executable_from_path(self, identify):
        launch = parallel.selection(self.app, {}, 2, None)
        self.assertEqual(launch, {'program': str(self.chosen / 'mpiexec'), 'ranks': 2,
                                  'flags': ['-n', '2', str(self.chosen / 'pvbatch'), '--force-offscreen-rendering']})
        (self.chosen / 'pvbatch').unlink()
        with self.assertRaises(Fault) as raised:
            parallel.selection(self.app, {}, 2, None)
        self.assertEqual(raised.exception.code, 'APPLICATION_NOT_FOUND')

    @mock.patch.object(parallel, 'identify', side_effect=[({'version': '5.13.2'}, None), (None, 'no MPI world')])
    def test_explicit_installation_cannot_fall_back_to_another(self, identify):
        for code in ('UNSUPPORTED_APPLICATION_VERSION', 'APPLICATION_INCOMPATIBLE'):
            with self.assertRaises(Fault) as raised:
                parallel.selection(self.app, {}, 2, {})
            self.assertEqual(raised.exception.code, code)
            candidate, = raised.exception.observed['candidates']
            self.assertEqual(candidate['program'], str(self.chosen / 'mpiexec'))
            self.assertEqual(candidate['status'], 'unsupported' if code == 'UNSUPPORTED_APPLICATION_VERSION' else 'unknown')

    def test_unqualified_exports_are_refused_even_without_readiness(self):
        for encoding in ('csv', 'vtu'):
            with self.assertRaises(Fault) as raised:
                parallel.selection(self.app, {'exports': [{'format': encoding}]}, 2, None)
            self.assertEqual(raised.exception.code, 'UNSUPPORTED_PARALLEL_EXPORT')
            self.assertIn('one rank', raised.exception.message)
