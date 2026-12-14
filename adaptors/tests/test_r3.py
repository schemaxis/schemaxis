# Copyright (C) 2026 David L. F. Gaden.
"""Reference workflow R3: ParaView on a CFD case, time x slice position x colouring x camera.

The case is not in this repository. Set SCHEMAXIS_R3_CASE to the `.foam` file of an
OpenFOAM case that has the times 0.8 and 1 and the cell fields U and p, and
SCHEMAXIS_PARAVIEW to ParaView's pvpython where it is not on the search path.
"""
import csv
import gzip
import json
import os
import pathlib
import shutil
import tempfile
import unittest

from acceptance import alone_against_together
from schemaxis_core import Fault, Session, check, compare, plan, register
from schemaxis_adaptors.paraview import ParaView

R3 = pathlib.Path(__file__).resolve().parents[1] / 'reference' / 'r3'
CASE = os.environ.get('SCHEMAXIS_R3_CASE')
register(ParaView())


def load(name):
    with open(R3 / name, encoding='utf-8') as handle:
        return json.load(handle)


def missing():
    if not CASE or not os.path.exists(CASE):
        return 'R3 needs a case: set SCHEMAXIS_R3_CASE'
    return missing_paraview()


def missing_paraview():
    try:
        ParaView().locate()
    except Fault as fault:
        return fault.message


class Inspection(unittest.TestCase):
    """Layers 2 and 3 without ParaView or a case: the check, the order, what a job reads."""

    def test_time_changes_least_often_then_the_slice_then_the_colouring_then_the_camera(self):
        self.assertEqual(check(load('template.json'), load('parameters.json'), readiness=False), [])
        checked = plan(load('template.json'), load('parameters.json'))
        names = [name for sweep in checked.order for name in checked.lookup.named[sweep]]
        changes = {name: sum(checked.position(before)[sweep] != checked.position(after)[sweep]
                             for before, after in zip(checked.sequence, checked.sequence[1:]))
                   for name, sweep in zip(names, checked.order)}
        self.assertEqual((checked.states, len(checked.jobs)), (16, 16))
        self.assertEqual(changes, {'time': 1, 'position': 3, 'field': 7, 'direction': 15})

    def test_a_job_reads_the_mesh_and_its_own_time_of_the_fields_it_names(self):
        folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        for part in ('processor0', 'processor1'):
            for name in ('constant/polyMesh/points', '0.8/U', '0.8/p', '0.8/nut', '1/U', '1/polyMesh/points'):
                (folder / part / name).parent.mkdir(parents=True, exist_ok=True)
                (folder / part / name).write_text(name)
        (folder / 'case.foam').write_text('')
        document = {'time': 1, 'nodes': [{'id': 'case', 'filter': 'readOpenFOAM',
                                          'options': {'file': 'case.foam', 'cellArrays': ['U', 'p']}}]}
        self.assertEqual(sorted(ParaView().files(document, str(folder))), [
            'case', 'case/processor0/1/U', 'case/processor0/1/polyMesh', 'case/processor0/constant/polyMesh',
            'case/processor1/1/U', 'case/processor1/1/polyMesh', 'case/processor1/constant/polyMesh'])

    def test_selected_fields_bind_compressed_payloads_alongside_plain_siblings(self):
        folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        for time in ('1', '2'):
            (folder / time).mkdir()
            for name in ('p.gz', 'nut.gz'):
                (folder / time / name).write_bytes(b'field contents')
        (folder / '1/p').write_text('plain field')
        (folder / 'case.foam').touch()
        document = {'time': 1, 'nodes': [{'id': 'case', 'filter': 'readOpenFOAM',
                                          'options': {'file': 'case.foam', 'cellArrays': ['p']}}]}
        keys = ['case', 'case/1/p', 'case/1/p.gz']
        self.assertEqual(sorted(ParaView().files(document, str(folder))), keys)
        self.assertEqual(ParaView().files(document, str(folder))['case/1/p.gz'], str(folder / '1/p.gz'))
        del document['time']
        self.assertEqual(sorted(ParaView().files(document, str(folder))), [*keys, 'case/2/p.gz'])
        (folder / '1/p.gz').unlink()
        self.assertEqual(sorted(ParaView().files(document, str(folder))), ['case', 'case/1/p', 'case/2/p.gz'])

    def test_stored_times_must_be_finite_numeric_directories(self):
        with tempfile.TemporaryDirectory() as scratch:
            folder = pathlib.Path(scratch)
            for name in ('0', '+2.5', '-4', '3e-1', '1e999', 'inf', 'nan'):
                (folder / name).mkdir()
            (folder / '99').touch()
            (folder / 'case.foam').touch()
            options = {'file': 'case.foam'}
            document = {'time': 'all', 'nodes': [{'id': 'case', 'filter': 'readOpenFOAM', 'options': options}]}
            adaptor = ParaView()
            self.assertEqual(adaptor.selected(document, scratch, ''), {'/time': [-4, 0.3, 2.5]})
            options['skipZero'] = False
            self.assertEqual(adaptor.selected(document, scratch, ''), {'/time': [-4, 0, 0.3, 2.5]})
            del document['time']
            self.assertEqual(sorted(adaptor.files(document, scratch)),
                             ['case', 'case/+2.5', 'case/-4', 'case/0', 'case/3e-1'])

    def test_decomposed_time_selection_uses_the_union_of_numbered_processor_directories(self):
        with tempfile.TemporaryDirectory() as scratch:
            folder = pathlib.Path(scratch)
            for name in ('5', 'processor0/1', 'processor1/2', 'processor10/3', 'processorSaved/30', 'processor2x/40'):
                (folder / name).mkdir(parents=True)
            (folder / 'processor4').touch()
            (folder / 'case.foam').touch()
            options = {'file': 'case.foam'}
            document = {'time': 'all', 'nodes': [{'id': 'case', 'filter': 'readOpenFOAM', 'options': options}]}
            adaptor = ParaView()
            self.assertEqual(adaptor.selected(document, scratch, ''), {'/time': [1, 2, 3]})
            options['caseType'] = 'Reconstructed Case'
            self.assertEqual(adaptor.selected(document, scratch, ''), {'/time': [5]})


def foam_payload(path, kind, body, compressed=False):
    """Write a tiny ASCII OpenFOAM payload in the requested storage format."""
    header = f'FoamFile\n{{\n version 2.0;\n format ascii;\n class {kind};\n object {path.name};\n}}\n'
    if compressed:
        path.with_suffix('.gz').write_bytes(gzip.compress((header + body).encode()))
    else:
        path.write_text(header + body, encoding='utf-8')


@unittest.skipIf(missing_paraview(), missing_paraview())
class ReaderCache(unittest.TestCase):
    """Native cache checks on one cell with separate input and output folders."""

    def test_a_different_request_for_the_same_stored_time_observes_field_changes(self):
        with tempfile.TemporaryDirectory() as scratch:
            folder = pathlib.Path(scratch)
            inputs = folder / 'inputs'
            mesh = inputs / 'constant/polyMesh'
            mesh.mkdir(parents=True)
            (inputs / '1').mkdir()
            marker = inputs / 'case.foam'
            marker.touch()
            foam_payload(mesh / 'points', 'vectorField',
                         '8\n((0 0 0) (1 0 0) (1 1 0) (0 1 0) (0 0 1) (1 0 1) (1 1 1) (0 1 1))\n')
            foam_payload(mesh / 'faces', 'faceList',
                         '6\n(4(0 3 2 1) 4(4 5 6 7) 4(0 1 5 4) 4(1 2 6 5) 4(2 3 7 6) 4(3 0 4 7))\n')
            foam_payload(mesh / 'owner', 'labelList', '6\n(0 0 0 0 0 0)\n')
            foam_payload(mesh / 'neighbour', 'labelList', '0\n()\n')
            foam_payload(mesh / 'boundary', 'polyBoundaryMesh',
                         '1\n(walls { type wall; nFaces 6; startFace 0; })\n')
            document = {'version': 'schemaxis/1', 'time': 1, 'nodes': [
                {'id': 'data', 'filter': 'readOpenFOAM',
                 'options': {'file': str(marker), 'cellArrays': ['p'], 'regions': ['internalMesh']}},
                {'id': 'integral', 'filter': 'integrate', 'inputs': {'input': 'data'}}]}
            workflow = {'version': 'schemaxis.workflow/2', 'stages': [{'id': 'view', 'document': document}]}
            pressure = inputs / '1/p'
            field = 'dimensions [0 2 -2 0 0 0]; internalField uniform {}; boundaryField {{ walls {{ type zeroGradient; }} }}\n'
            with Session() as held:
                foam_payload(pressure, 'volScalarField', field.format(1), compressed=True)
                self.assertEqual(self.pressure(held, workflow, folder / 'before', 1), '1')
                foam_payload(pressure, 'volScalarField', field.format(5))
                pressure.with_suffix('.gz').unlink()
                document['time'] = 1.1
                self.assertEqual(self.pressure(held, workflow, folder / 'after', 0), '5')
                with Session() as fresh:
                    self.assertEqual(self.pressure(fresh, workflow, folder / 'fresh', 1), '5')
                pressure.unlink()
                document['time'] = 1.2
                self.assertIsNone(self.pressure(held, workflow, folder / 'removed', 0))
                foam_payload(pressure, 'volScalarField', field.format(9), compressed=True)
                document['time'] = 1.3
                self.assertEqual(self.pressure(held, workflow, folder / 'restored', 0), '9')

    def pressure(self, session, workflow, folder, starts):
        """Return the integrated pressure from the completed unit cube run."""
        run = session.run(workflow, folder=folder)
        self.assertEqual(run['status'], 'complete', run.get('fault'))
        self.assertEqual(run['summary']['starts'], starts)
        with (folder / run['states'][0]['view']['integral']).open() as handle:
            row, = csv.DictReader(handle)
        return row.get('p')


@unittest.skipIf(missing(), missing())
class ReferenceWorkflow3(unittest.TestCase):
    def setUp(self):
        self.folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def made(self, name):
        """What ParaView had to make, job by job, the job that made most last."""
        return sorted((line for log in (self.folder / name / 'jobs').glob('*.log')
                       for line in log.read_text().splitlines() if line.startswith('made')), reverse=True)

    def test_after_a_release_the_case_is_still_read_and_the_results_are_the_same(self):
        template, values = load('template.json'), load('parameters.json')
        values['definitions']['case'] = CASE
        with Session() as session:
            before = session.run(template, values, self.folder / 'before')
            worker, = session.workers.values()
            self.assertGreater(worker.release(), 0)
            after = session.run(template, values, self.folder / 'after')
        self.assertEqual((compare(before, after), after['summary']['starts']), ([], 0))
        self.assertEqual(self.made('after'), ['made []'] * 15 + ["made ['cut', 'integral']"])

    def test_same_results_as_every_state_run_on_its_own_with_the_case_read_once(self):
        template, values = load('template.json'), load('parameters.json')
        values['definitions']['case'] = CASE
        together, alone = alone_against_together(self, template, values, self.folder)
        self.assertEqual(together['summary'], {**together['summary'], 'states': 16, 'jobs': 16, 'run': 16, 'starts': 1})
        self.assertEqual(alone, 16)
        reused = [job['reusedOutputs'] for job in together['jobs'].values() if 'reusedOutputs' in job]
        self.assertEqual(len(reused), 12)
        self.assertEqual(len({group['integral'] for group in reused}), 4)
        self.assertTrue(all(set(group) == {'integral'} for group in reused))
        pictures = {job['outputs']['picture']['sha256'] for job in together['jobs'].values()}
        self.assertGreater(len(pictures), 2, 'only the camera changed the image. Check the renderer and slice fields')
        self.assertEqual(self.made('together'), ['made []'] * 15 + ["made ['case', 'cut', 'integral']"])
        outputs = sorted(path.name for path in (self.folder / 'together' / 'outputs' / 'view').iterdir())
        self.assertEqual(len(outputs), 48)
        self.assertIn('picture__position_0.6__time_0.8__direction_list_1_1_-0.5__field_p.png', outputs)


if __name__ == '__main__':
    unittest.main()
