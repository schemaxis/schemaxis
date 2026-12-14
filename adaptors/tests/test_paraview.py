# Copyright (C) 2026 David L. F. Gaden.
"""ParaView's vocabulary: what every declared operation has, and the pattern of the test
each operation is accepted by. Set SCHEMAXIS_PARAVIEW to ParaView's pvpython where it is
not on the search path; the tests that need it are skipped without it."""
import pathlib
import shutil
import tempfile
import unittest

from acceptance import alone_against_together
from schemaxis_core import Fault, check, register
from schemaxis_adaptors.paraview import TYPES, VOCABULARY, ParaView

register(ParaView())


def values(*given):
    return {'$analytic': {'type': 'values', 'values': list(given)}}


def workflow(*nodes, scenes=(), **variables):
    document = {'version': 'schemaxis/1', 'nodes': list(nodes), 'scenes': list(scenes)}
    return {'version': 'schemaxis.workflow/2', **variables, 'stages': [{'id': 'view', 'document': document}]}


def missing():
    try:
        ParaView().locate()
    except Fault as fault:
        return fault.message


CUT = workflow({'id': 'data', 'filter': 'wavelet'},
               {'id': 'cut', 'filter': 'slice', 'inputs': {'input': 'data'},
                'options': {'origin': [{'$expr': 'position'}, 0, 0], 'normal': {'$expr': 'normal'}}},
               {'id': 'sum', 'filter': 'integrate', 'inputs': {'input': 'cut'}},
               scenes=[{'id': 'picture', 'geometry': ['cut']}],
               settings={'position': 0}, definitions={'normal': [1, 0, 0]})
SWEPT = {'version': 'schemaxis.parameters/1', 'settings': {'position': values(-6, -1, 3)},
         'definitions': {'normal': values([1, 1, 0], [1, 2, 0])}}


class Vocabulary(unittest.TestCase):
    """Without ParaView: the declarations, and the faults of a document that breaks them."""

    def test_every_operation_and_option_says_what_it_means_and_what_it_sets(self):
        for name, operation in VOCABULARY.items():
            with self.subTest(operation=name):
                self.assertTrue(operation['native'] and operation['meaning'].endswith('.') and operation['search'])
                for option in operation['options'].values():
                    self.assertTrue(option['type'] in TYPES and option['sets'] and option['meaning'].endswith('.'))

    def test_faults(self):
        cut = {'id': 'cut', 'filter': 'slice', 'inputs': {'input': 'data'}}
        for code, nodes in (
                ('UNKNOWN_FILTER', [{'id': 'data', 'filter': 'waves'}]),
                ('INVALID_OPTION', [{'id': 'data', 'filter': 'wavelet', 'options': {'center': [0, 0, 0]}}]),
                ('INVALID_OPTION', [{'id': 'data', 'filter': 'wavelet', 'options': {'centre': [0, 0]}}]),
                ('INVALID_OPTION', [{'id': 'data', 'filter': 'wavelet'}, {**cut, 'options': {'origin': [0, 0, 0]}}]),
                ('INVALID_INPUT', [{'id': 'data', 'filter': 'wavelet'},
                                   {**cut, 'inputs': {}, 'options': {'origin': [0, 0, 0], 'normal': [1, 0, 0]}}])):
            with self.subTest(code=code, nodes=nodes):
                problems = check(workflow(*nodes), readiness=False)
                self.assertEqual([problem['code'] for problem in problems], [code])
                self.assertTrue(problems[0]['location'].startswith('/stages/0/document/nodes/'))


@unittest.skipIf(missing(), missing())
class Pattern(unittest.TestCase):
    """With ParaView, on generated data: the test an operation is accepted by."""

    def setUp(self):
        self.folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def test_a_swept_option_is_set_on_the_open_filter_and_gives_what_a_fresh_one_gives(self):
        together, alone = alone_against_together(self, CUT, SWEPT, self.folder)
        self.assertEqual((together['summary']['run'], together['summary']['starts'], alone), (6, 1, 6))
        made = sorted(line for log in (self.folder / 'together' / 'jobs').glob('*.log')
                      for line in log.read_text().splitlines() if line.startswith('made'))
        self.assertEqual(made, ["made ['data', 'cut', 'sum']"] + ['made []'] * 5)
        tables = {path.name: path.read_text()
                  for path in (self.folder / 'together' / 'outputs' / 'view').glob('sum*.csv')}
        slanted = [text for name, text in sorted(tables.items()) if name.endswith('normal_list_1_1_0.csv')]
        self.assertEqual(len(set(slanted)), 3)      # the origin was applied: three areas
        self.assertNotIn(tables['sum__position_-1__normal_list_1_2_0.csv'], slanted)    # and the normal


if __name__ == '__main__':
    unittest.main()
