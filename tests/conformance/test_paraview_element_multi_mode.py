# Copyright (C) 2026 David L. F. Gaden.
"""Bounded serial qualification of the ordinary nodes produced by multi-mode."""
import json
from pathlib import Path
import tempfile
import unittest
from schemaxis.adaptors.paraview.job import run
from schemaxis.adaptors.paraview.mvp.runners import find_paraview
from schemaxis.identity_rename import rename_identity
from schemaxis.storage import digest


@unittest.skipUnless(find_paraview(), 'set SCHEMAXIS_PARAVIEW_ROOTS to a ParaView installation')
class ElementMultiMode(unittest.TestCase):
    def test_four_independent_named_extracts_and_grouped_selection(self):
        names = ['internalMesh', 'WT_wall_XP', 'WT_wall_XM', 'Inlet']
        sources = [{'id': '004_031_9d_case' if i == 0 else 'part' + str(i),
                    'filter': 'sphere', 'options': {'centre': [i * 4, 0, 0]}}
                   for i in range(4)]
        extracts = [{'id': 'extractBlock_' + name, 'filter': 'extractBlock',
                     'inputs': {'input': 'allRegions'}, 'options': {'selectors': ['//' + name]}}
                    for name in names]
        grouped = {'id': 'bothWalls', 'filter': 'extractBlock', 'inputs': {'input': 'allRegions'},
                   'options': {'selectors': ['//WT_wall_XP', '//WT_wall_XM']}}
        document = {'version': 'schemaxis/1', 'nodes': sources + [
            {'id': 'allRegions', 'filter': 'group', 'inputs': {'input': [node['id'] for node in sources]},
             'options': {'names': names}}] + extracts + [grouped],
            'scenes': [{'id': 'parts', 'geometry': [node['id'] for node in extracts] + ['bothWalls']}]}
        # Exercise the pure shared transaction before native execution. Source,
        # producer and published extract references must all survive independently.
        for index, new_name in ((0, '004_renamed'), (4, 'renamedRegions'), (5, 'renamed_internalMesh')):
            document = rename_identity(document, '/nodes/' + str(index) + '/id', new_name,
                                       digest(document))['input']
        extracts = document['nodes'][5:9]
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / 'result'
            result = run(document, directory, timeout=120)
            self.assertTrue(result['verified'])
            receipt = json.loads((directory / 'verification.json').read_text())
            artifacts = receipt['artifacts']
            self.assertEqual(len(artifacts), 5)
            # Independent fresh-file verification is part of job.run; inspect the
            # actual receipt's spatial evidence in addition to its success flag.
            evidence = json.dumps(receipt)
            for node in extracts:
                self.assertIn(node['id'], evidence)
            self.assertNotIn('extractBlock_internalMesh', evidence)
            self.assertTrue(all(artifact['identity']['node'] in [node['id'] for node in extracts] + ['bothWalls']
                                for artifact in artifacts), artifacts)
            for index, name in enumerate(names):
                self.assertEqual(artifacts[index]['data']['names'], [name])
                self.assertTrue(artifacts[index]['verified'])
            self.assertEqual(artifacts[-1]['data']['names'], names[1:3])
            observations = receipt['states'][0]['observations']
            cells = [observations[node['id']]['cells'] for node in extracts]
            self.assertTrue(all(count > 0 for count in cells), cells)
            self.assertEqual(observations['bothWalls']['cells'], cells[1] + cells[2])
            for index, node in enumerate(extracts):
                bounds = observations[node['id']]['bounds']
                self.assertAlmostEqual((bounds[0] + bounds[1]) / 2, index * 4, places=5)
