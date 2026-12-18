# Copyright (C) 2026 David L. F. Gaden.
"""The core's three layers, exercised with console commands only."""
import hashlib
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from schemaxis_core import Adaptor, Fault, Session, check, compare, plan, register, run
from schemaxis_core.adaptors import file_digest
from schemaxis_core.command import Command
from schemaxis_core.__main__ import main
from schemaxis_core.naming import named

R1 = pathlib.Path(__file__).resolve().parents[1] / 'reference' / 'r1'
COMMAND = 'schemaxis.command/1'


def stage(identity, command, **document):
    return {'id': identity, 'document': {'version': COMMAND, 'command': command, **document}}


def workflow(*stages, **sections):
    return {'version': 'schemaxis.workflow/2', 'stages': list(stages), **sections}


def parameters(**settings):
    return {'version': 'schemaxis.parameters/1', 'settings': settings}


def series(*values, sync=None):
    spec = {'type': 'values', 'values': list(values)}
    return {'$analytic': {**spec, 'sync': sync} if sync else spec}


def echo(identity, expression):
    """A stage that writes the value of an expression to out.txt."""
    return stage(identity, ['sh', '-c', {'$expr': f"'echo ' + {expression} + ' > out.txt'"}],
                 outputs={'out': {'path': 'out.txt', 'type': 'text'}})


def codes(template, values=None):
    return [problem['code'] for problem in check(template, values, readiness=False)]


class Folder(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)

    def path(self, *parts):
        return os.path.join(self.folder, *parts)

    def read(self, *parts):
        with open(self.path(*parts), encoding='utf-8') as handle:
            return handle.read()

    def output(self, record, state, stage, name='out'):
        """What one state's output holds, found through the record."""
        return self.read(record['folder'], record['states'][state][stage][name])


class Inspection(unittest.TestCase):
    """Layer 3: the whole workflow is checked without starting anything."""

    def test_nothing_is_started(self):
        template = workflow(stage('a', ['no-such-program', {'$expr': 'text(n * 2)'}],
                                  outputs={'out': {'path': 'out.txt', 'type': 'text'}}),
                            stage('b', ['also-missing', {'$artifact': 'a', 'name': 'out'}]),
                            settings={'n': series(1, 2, 3)})
        with mock.patch.object(subprocess, 'Popen', side_effect=AssertionError('a process was started')):
            self.assertEqual(check(template, readiness=False), [])
            self.assertEqual(plan(template).states, 3)
        self.assertEqual([problem['code'] for problem in check(template)], ['APPLICATION_NOT_FOUND'])

    def test_states_are_numbered_like_digits(self):
        template = workflow(echo('a', 'p + q'), settings={'p': series('a0', 'a1', 'a2'), 'q': series('b0', 'b1')})
        checked = plan(template)
        seen = [[checked.position(state)[sweep] for sweep in checked.order] for state in range(checked.states)]
        self.assertEqual(seen, [[0, 0], [1, 0], [2, 0], [0, 1], [1, 1], [2, 1]])

    def test_synchronised_sweeps_step_together(self):
        template = workflow(echo('a', 'p + q'), settings={'p': series('a0', 'a1', sync='s'),
                                                          'q': series('b0', 'b1', sync='s')})
        self.assertEqual(plan(template).states, 2)
        template['settings']['q'] = series('b0', 'b1', 'b2', sync='s')
        self.assertEqual(codes(template), ['SWEEP_LENGTH_MISMATCH'])

    def test_a_sweep_nobody_reads_adds_no_states(self):
        template = workflow(echo('a', 'p'), settings={'p': series('x', 'y'), 'unused': series(1, 2, 3)})
        self.assertEqual(plan(template).states, 2)

    def test_states_that_give_a_stage_the_same_document_share_a_job(self):
        template = workflow(echo('a', 'text(n)'), echo('b', 'stages.a.out'), echo('c', "'fixed'"),
                            settings={'n': series(5, 7, 5)})
        jobs = {(job.stage.id, tuple(job.states)) for job in plan(template).jobs.values()}
        self.assertEqual(jobs, {('a', (0, 2)), ('a', (1,)), ('b', (0, 2)), ('b', (1,)), ('c', (0, 1, 2))})

    def test_a_sweep_that_reaches_an_early_stage_changes_least_often(self):
        template = workflow(echo('a', 'early'), echo('b', 'stages.a.out + late'), echo('c', 'last'),
                            settings={'early': series('p0', 'p1'), 'late': series('q0', 'q1'),
                                      'last': series('r0', 'r1')})
        checked = plan(template)
        seen = [[checked.position(state)[sweep] for sweep in checked.order] for state in checked.sequence]
        self.assertEqual(seen, [[0, 0, 0], [0, 0, 1], [0, 1, 0], [0, 1, 1], [1, 0, 0], [1, 0, 1], [1, 1, 0], [1, 1, 1]])
        self.assertEqual(checked.sequence, [0, 4, 2, 6, 1, 5, 3, 7])
        self.assertEqual([job.stage.id for job in checked.jobs.values()], ['a', 'b', 'c', 'c', 'b', 'a', 'b', 'b'])

    def test_declared_sweep_linear_series_and_document_reference(self):
        template = workflow(
            echo('a', 'text(row) + text(step) + text(copy)'),
            sweeps=[{'name': 'table', 'values': [{'n': 1}, {'n': 2}]}],
            settings={'row': {'$sweep': 'table', 'path': ['n']},
                      'step': {'$analytic': {'type': 'linear', 'start': 0, 'end': 1, 'count': 3}},
                      'copy': {'$document': '/settings/row'}})
        checked = plan(template)
        self.assertEqual((checked.states, checked.order), (6, ['table', '/settings/step']))

    def test_faults(self):
        out = {'out': {'path': 'out.txt', 'type': 'text'}}
        cases = {
            'EXPR_UNKNOWN_NAME': workflow(echo('a', 'missing')),
            'EXPR_TYPE': workflow(echo('a', 'n'), settings={'n': 1}),
            'EXPR_AMBIGUOUS_NAME': workflow(echo('a', 'n'), settings={'n': 'x'}, definitions={'n': 'y'}),
            'UNKNOWN_STAGE': workflow(stage('a', ['cat', {'$artifact': 'nowhere', 'name': 'out'}])),
            'LATER_STAGE': workflow(stage('a', ['cat', {'$artifact': 'b', 'name': 'out'}]), echo('b', "'x'")),
            'UNKNOWN_OUTPUT': workflow(echo('a', "'x'"), stage('b', ['cat', {'$artifact': 'a', 'name': 'other'}])),
            'TYPE_MISMATCH': workflow(echo('a', "'x'"), stage('b', ['cat', 'in'], inputs={
                'in': {'source': {'$artifact': 'a', 'name': 'out'}, 'type': 'mesh'}})),
            'DOCUMENT_CYCLE': workflow(echo('a', 'p'), settings={'p': {'$document': '/settings/q'},
                                                                 'q': {'$document': '/settings/p'}}),
            'EXPANSION_TOO_LARGE': workflow(echo('a', 'p'), settings={'p': series('x', 'y', 'z')}, maxStates=2),
            'UNKNOWN_DOCUMENT_VERSION': workflow({'id': 'a', 'document': {'version': 'schemaxis.unknown/1'}}),
            'INVALID_PATH': workflow(stage('a', ['true'], outputs={'out': {'path': '../out.txt', 'type': 'text'}})),
            'INVALID_STAGE': workflow(stage('a', ['true'], outputs=out), stage('a', ['true'], outputs=out)),
        }
        for code, template in cases.items():
            with self.subTest(code):
                self.assertEqual(codes(template), [code])

    def test_every_broken_stage_is_reported(self):
        template = workflow(echo('a', 'missing'), echo('b', 'gone'))
        self.assertEqual(codes(template), ['EXPR_UNKNOWN_NAME', 'EXPR_UNKNOWN_NAME'])
        template = workflow(echo('a', 'missing'), echo('b', 'stages.a.out'), echo('c', 'stages.a.out'))
        self.assertEqual(codes(template), ['EXPR_UNKNOWN_NAME'])

    def test_parameters_replace_template_variables_of_the_same_type(self):
        template = workflow(echo('a', 'text(n)'), settings={'n': 5})
        self.assertEqual(plan(template, parameters(n=series(1, 2))).states, 2)
        self.assertEqual(codes(template, parameters(n='five')), ['PARAMETER_TYPE'])
        self.assertEqual(codes(template, parameters(m=1)), ['UNKNOWN_PARAMETER'])
        self.assertEqual(template['settings']['n'], 5)

    def test_a_stage_document_has_names_of_its_own(self):
        own = echo('a', 'text(n) + text(workflow.settings.n)')
        own['document']['settings'] = {'n': 1}
        template = workflow(own, settings={'n': 2})
        self.assertEqual(codes(template), [])


class Execution(Folder):
    """Layer 2: no work is done twice, and results equal those of jobs run on their own."""

    def test_worker_counts_and_fractional_resource_limits(self):
        task = stage('a', ['true'])
        for count in (0.5, 1.5, True, float('nan'), float('inf')):
            with self.subTest(count=count), self.assertRaises(Fault) as raised:
                run(workflow(task, execution={'maxWorkers': count}), folder=self.path('bad'))
            self.assertEqual(raised.exception.location, '/execution/maxWorkers')
            self.assertFalse(os.path.exists(self.path('bad', 'run.json')))
        with self.assertRaises(Fault) as raised:
            run(workflow(task, execution={'cpus': 0.5}), folder=self.path('bad'))
        self.assertEqual(raised.exception.observed, {'needed': 1, 'allowed': 0.5})
        fractional = {'cpus': 0.5, 'memoryMB': 0.5}
        for name, workers in [('implicit', {}), ('explicit', {'maxWorkers': 1.0})]:
            template = workflow({**task, 'execution': fractional}, execution={**fractional, **workers})
            record = run(template, folder=self.path(name))
            self.assertEqual((record['status'], record['summary']['run']), ('complete', 1))

    def test_outputs_feed_later_stages_as_files_and_as_values(self):
        template = workflow(
            echo('a', 'text(n)'),
            stage('double', ['sh', '-c', 'echo $(( $(cat in.txt) * 2 )) > twice.json'],
                  inputs={'in.txt': {'$artifact': 'a', 'name': 'out'}},
                  outputs={'twice': {'path': 'twice.json', 'type': 'scalar', 'value': 'json'}}),
            echo('c', 'text(stages.double.twice + 1)'),
            settings={'n': series(5, 7)})
        record = run(template, folder=self.path('run'))
        self.assertEqual([self.output(record, state, 'c') for state in (0, 1)], ['11\n', '15\n'])
        self.assertEqual(record['states'][1], {'a': {'out': 'outputs/a/out__n_7.txt'},
                                               'double': {'twice': 'outputs/double/twice__n_7.json'},
                                               'c': {'out': 'outputs/c/out__n_7.txt'}})
        self.assertEqual(record['summary'], {**record['summary'], 'states': 2, 'jobs': 6, 'run': 6, 'linked': 0})
        with open(self.path('run', 'run.json'), encoding='utf-8') as handle:
            self.assertEqual(json.load(handle)['status'], 'complete')

    def test_a_repeated_state_is_the_same_output_not_a_second_run(self):
        template = workflow(echo('a', 'text(n)'), settings={'n': series(5, 7, 5)})
        record = run(template, folder=self.path('run'))
        self.assertEqual(record['summary']['run'], 2)
        self.assertEqual(record['states'][0], record['states'][2])
        self.assertEqual(sorted(os.listdir(self.path('run', 'outputs', 'a'))), ['out__n_5.txt', 'out__n_7.txt'])

    def test_an_output_name_carries_every_sweep_that_reaches_it(self):
        template = workflow(
            echo('a', "text(n) + word"), echo('b', "stages.a.out + ' ' + text(pair)"), echo('c', "'fixed'"),
            sweeps=[{'name': 'case', 'values': [{'n': 1}, {'n': 2}]}],
            settings={'n': {'$sweep': 'case', 'path': ['n']}, 'word': series('x y', 'z'), 'pair': series(2.5)})
        record = run(template, folder=self.path('run'))
        self.assertEqual(sorted(os.listdir(self.path('run', 'outputs', 'a'))), [
            'out__case_0__word_x.x20.y.txt', 'out__case_0__word_z.txt',
            'out__case_1__word_x.x20.y.txt', 'out__case_1__word_z.txt'])
        self.assertEqual(record['states'][3]['b'], {'out': 'outputs/b/out__case_1__word_z__pair_2.5.txt'})
        self.assertEqual(named('sub/out.tar.gz', {'pair': [1, 2.5], 'on': True, 'word': '7'}),
                         'sub/out.tar__pair_list_1_2.5__on_true__word_.x37..gz')
        self.assertEqual(os.listdir(self.path('run', 'outputs', 'c')), ['out.txt'])

    def test_the_record_says_every_set_of_sweep_values_an_output_is_the_result_for(self):
        cases = [{'n': -2, 'grid': [[1, 2]]}, {'n': 2, 'grid': [[1, 2]]}]
        described = {'$expr': "'echo ' + text(n * n) + ' > out.txt; echo {} > out.txt.metadata.json'"}
        template = workflow(
            stage('a', ['sh', '-c', described], outputs={'out': {'path': 'out.txt', 'type': 'text'}}),
            echo('c', "'fixed'"), sweeps=[{'name': 'case', 'values': cases}],
            settings={'n': {'$sweep': 'case', 'path': ['n']}})
        record = run(template, folder=self.path('run'))
        jobs = {job['stage']: job for job in record['plan']['jobs']}
        both = [{'case': cases[0]}, {'case': cases[1]}]
        self.assertEqual((jobs['a']['properties'], jobs['a']['sweepValues']), ({'case': 0}, both))
        self.assertEqual(jobs['c']['sweepValues'], [{}])
        described = json.loads(self.read('run', record['states'][1]['a']['out'] + '.metadata.json'))
        self.assertEqual(described['sweepValues'], both)

    def test_jobs_with_the_same_input_contents_are_one_job(self):
        template = workflow(echo('a', "text(n) + ' > /dev/null; echo same'"), stage(
            'b', ['tr', 'a-z', 'A-Z'], stdin='in', stdout='out', inputs={'in': {'$artifact': 'a', 'name': 'out'}},
            outputs={'out': {'path': 'out', 'type': 'text'}}), settings={'n': series(1, 2)})
        summary = run(template, folder=self.path('run'))['summary']
        self.assertEqual((summary['jobs'], summary['run'], summary['linked']), (4, 3, 1))
        record = run(template, folder=self.path('again'))
        self.assertEqual(self.output(record, 1, 'b'), 'SAME\n')

    def test_a_file_outside_the_run_is_read_for_its_content_once_in_a_run(self):
        given = self.path('given.txt')
        pathlib.Path(given).write_text('given\n')
        template = workflow(stage('a', ['sh', '-c', {'$expr': "'cat in.txt > out.txt; echo ' + text(n) + ' >> out.txt'"}],
                                  inputs={'in.txt': 'given.txt'}, outputs={'out': {'path': 'out.txt', 'type': 'text'}}),
                            settings={'n': series(1, 2, 3)})
        with mock.patch('schemaxis_core.session.file_digest', side_effect=file_digest) as read, Session() as session:
            first = session.run(template, folder=self.path('first'), base=self.folder)
            pathlib.Path(given).write_text('changed\n')
            second = session.run(template, folder=self.path('second'), base=self.folder)
        self.assertEqual([call.args[0] for call in read.call_args_list].count(given), 2)
        self.assertEqual((self.output(first, 2, 'a'), self.output(second, 2, 'a')), ('given\n3\n', 'changed\n3\n'))

    def test_a_file_from_outside_the_run_is_copied_into_it_once(self):
        given, out = self.path('given.txt'), {'out': {'path': 'out.txt', 'type': 'text'}}
        pathlib.Path(given).write_text('given\n')
        template = workflow(*(stage(identity, ['sh', '-c', f'cat in.txt > out.txt; echo {identity} >> out.txt'],
                                    inputs={'in.txt': 'given.txt'}, outputs=out) for identity in 'ab'))
        record = run(template, folder=self.path('run'), base=self.folder)
        kept = [os.path.join(folder, name)
                for folder, _, names in os.walk(self.path('run', 'inputs')) for name in names]
        pathlib.Path(given).write_text('changed\n')
        self.assertEqual([pathlib.Path(one).read_text() for one in kept], ['given\n'])
        self.assertEqual(self.output(record, 0, 'b'), 'given\nb\n')
        spoils = workflow(stage('a', ['sh', '-c', 'echo spoiled >> in.txt; cp in.txt out.txt'],
                                inputs={'in.txt': 'given.txt'}, outputs=out))
        with self.assertRaises(Fault) as raised:
            run(spoils, folder=self.path('spoilt'), base=self.folder)
        self.assertEqual((raised.exception.code, self.read('given.txt')), ('INPUT_CHANGED', 'changed\n'))

    def test_empty_folders_reach_publications_and_later_jobs(self):
        make = {'$expr': "'mkdir -p empty tree/nested/' + text(n) + '; echo content > tree/file'"}
        template = workflow(
            stage('make', ['sh', '-c', make], outputs={key: {'path': key, 'type': 'folder'}
                                                       for key in ('empty', 'tree')}),
            stage('read', ['sh', '-c', 'test -d empty && cat tree/file && ls tree/nested'],
                  inputs={key: {'$artifact': 'make', 'name': key} for key in ('empty', 'tree')},
                  stdout='out', outputs={'out': {'path': 'out', 'type': 'text'}}),
            settings={'n': series(1, 2)})
        record = run(template, folder=self.path('run'))
        for state, identity in enumerate(('1', '2')):
            made = record['states'][state]['make']
            self.assertTrue(os.path.isdir(self.path('run', made['empty'])))
            self.assertTrue(os.path.isdir(self.path('run', made['tree'], 'nested', identity)))
            self.assertEqual(self.output(record, state, 'read'), 'content\n' + identity + '\n')
        self.assertEqual(compare(record, record, [(0, 1)]),
                         [{'stage': name, 'output': output, 'states': [0, 1]}
                          for name, output in [('make', 'tree'), ('read', 'out')]])

    def test_external_empty_folders_and_reused_outputs(self):
        source = pathlib.Path(self.folder, 'source')
        (source / 'nested' / 'empty').mkdir(parents=True)
        template = workflow(*(stage(name, ['sh', '-c', 'test -d data/nested/empty'],
                                    inputs={'data': 'source'}, outputs={'out': {'path': 'data', 'type': 'folder'}})
                              for name in ('a', 'b')))
        record = run(template, folder=self.path('run'), base=self.folder)
        self.assertEqual(record['summary']['linked'], 1)
        for stage_id in ('a', 'b'):
            published = self.path('run', record['states'][0][stage_id]['out'])
            self.assertTrue(os.path.isdir(os.path.join(published, 'nested', 'empty')))
            self.assertEqual(file_digest(published), file_digest(source))

    def test_empty_folder_digests_and_existing_nonempty_tree_hashes(self):
        root = pathlib.Path(self.folder)
        (root / 'file').touch()
        expected = hashlib.sha256(b'file\0' + hashlib.sha256(b'').hexdigest().encode()).hexdigest()
        self.assertEqual(file_digest(root), expected)
        (root / 'empty').mkdir()
        self.assertNotEqual(file_digest(root / 'file'), file_digest(root / 'empty'))
        self.assertNotEqual(file_digest(root), expected)

    def test_a_job_has_its_own_copy_of_what_its_command_changes_and_a_link_to_the_rest(self):
        made = 'mkdir -p case/system case/mesh; echo first > case/system/control; echo big > case/mesh/points'

        def study(changes):
            given = {'source': {'$artifact': 'a', 'name': 'case'}, 'type': 'case', **changes}
            return workflow(
                stage('a', ['sh', '-c', made], outputs={'case': {'path': 'case', 'type': 'case'}}),
                stage('b', ['sh', '-c', {'$expr': "'echo ' + text(n) + ' >> case/system/control; echo x > case/y'"}],
                      inputs={'case': given}, outputs={'case': {'path': 'case', 'type': 'case'}}),
                settings={'n': series(1, 2)})

        record = run(study({'changes': ['system']}), folder=self.path('run'))
        cases = [self.path('run', record['states'][state][stage]['case']) for state in (0, 1) for stage in 'ab']
        self.assertEqual([pathlib.Path(case, 'system', 'control').read_text() for case in cases],
                         ['first\n', 'first\n1\n', 'first\n', 'first\n2\n'])
        points = [os.stat(os.path.join(case, 'mesh', 'points')).st_ino for case in cases]
        self.assertEqual(len(set(points)), 1)
        with mock.patch('builtins.open', wraps=open) as opened:
            run(study({'changes': ['system']}), folder=self.path('read'))
        read = [call for call in opened.call_args_list if str(call.args[0]).endswith('points') and 'rb' in call.args]
        self.assertEqual(len(read), 1)
        with self.assertRaises(Fault) as raised:
            run(study({}), folder=self.path('undeclared'))
        self.assertEqual((raised.exception.code, raised.exception.observed['files']),
                         ('INPUT_CHANGED', [os.path.join('case', 'system', 'control')]))
        self.assertEqual(codes(study({'changes': 'system'})), ['INVALID_COMMAND'])
        run(study({'changes': True}), folder=self.path('all'))

    def test_a_run_takes_nothing_from_an_earlier_run(self):
        template = workflow(echo('a', 'text(n)'), echo('b', 'text(m)'), echo('c', 'stages.a.out'),
                            settings={'n': 1, 'm': 1})
        with Session() as session:
            session.run(template, folder=self.path('first'))
            shutil.rmtree(self.path('first'))
            second = session.run(template, parameters(m=2), folder=self.path('second'))
        self.assertEqual((second['summary']['run'], second['summary']['linked']), (3, 0))
        self.assertEqual((self.output(second, 0, 'a'), self.output(second, 0, 'b')), ('1\n', '2\n'))

    def test_where_no_link_can_be_made_the_data_is_copied(self):
        with mock.patch('os.link', side_effect=OSError), self.assertLogs('schemaxis', 'WARNING'):
            record = run(workflow(echo('a', 'text(1)')), folder=self.path('run'))
        self.assertIn('could not make a link, so 2 bytes', record['summary']['warnings'][0])
        published = self.path('run', record['states'][0]['a']['out'])
        self.assertFalse(os.path.islink(published))
        self.assertEqual(self.output(record, 0, 'a'), '1\n')

    def test_independent_jobs_run_at_the_same_time_within_the_budget(self):
        def overlap(workers):
            script = 'date +%s%N > begin; sleep 0.3; date +%s%N > end'
            both = {'begin': {'path': 'begin', 'type': 'scalar', 'value': 'json'},
                    'end': {'path': 'end', 'type': 'scalar', 'value': 'json'}}
            template = workflow(stage('a', ['sh', '-c', script], outputs=both),
                                stage('b', ['sh', '-c', script + '; true'], outputs=both),
                                execution={'maxWorkers': workers})
            jobs = run(template, folder=self.path(f'run{workers}'))['jobs'].values()
            spans = [(job['outputs']['begin']['value'], job['outputs']['end']['value']) for job in jobs]
            return max(span[0] for span in spans) < min(span[1] for span in spans)
        self.assertTrue(overlap(2))
        self.assertFalse(overlap(1))

    def test_a_failed_job_stops_the_run_and_is_recorded(self):
        template = workflow(stage('a', ['sh', '-c', 'echo broken >&2; exit 3']), echo('b', "'x'"))
        with self.assertRaises(Fault) as raised:
            run(template, folder=self.path('run'))
        self.assertEqual((raised.exception.code, raised.exception.observed['exitCode']), ('JOB_FAILED', 3))
        self.assertIn('broken', raised.exception.observed['tail'])
        with open(self.path('run', 'run.json'), encoding='utf-8') as handle:
            self.assertEqual(json.load(handle)['status'], 'failed')

    def test_a_missing_output_and_a_used_folder_are_faults(self):
        template = workflow(stage('a', ['true'], outputs={'out': {'path': 'out.txt', 'type': 'text'}}))
        with self.assertRaises(Fault) as raised:
            run(template, folder=self.path('run'))
        self.assertEqual(raised.exception.code, 'OUTPUT_MISSING')
        with self.assertRaises(Fault) as raised:
            run(template, folder=self.path('run'))
        self.assertEqual(raised.exception.code, 'RUN_FOLDER_IN_USE')

    def test_the_record_is_there_while_a_run_is_going(self):
        def text(path):
            return {'path': path, 'type': 'text'}
        template = workflow(
            stage('a', ['sh', '-c', 'sleep 0.3; echo one > out.txt'], outputs={'out': text('out.txt')}),
            stage('b', ['sh', '-c', 'cat > got; cp ../../run.json seen.json'], stdin='in',
                  inputs={'in': {'$artifact': 'a', 'name': 'out'}}, outputs={'seen': text('seen.json')}))
        record = run(template, folder=self.path('run'))
        seen = json.loads(self.read('run', record['states'][0]['b']['seen']))
        self.assertEqual((seen['status'], seen['summary']['jobs'], seen['summary']['run'], seen['states']),
                         ('running', 2, 1, [{'a': record['states'][0]['a']}]))
        self.assertRegex(seen['written'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        self.assertEqual((record['status'], sorted(os.listdir(self.path('run')))),
                         ('complete', ['jobs', 'outputs', 'run.json']))


class Stopping(Folder):
    """A run can be stopped: its jobs end, what it published stays and its record says so."""

    def until(self, found):
        deadline = time.monotonic() + 10
        while not found():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)

    def gone(self, process):
        try:
            os.kill(process, 0)
        except ProcessLookupError:
            return True

    def long(self):
        """One quick job, then one that starts a process of its own and waits a minute for it."""
        waits = {'$expr': "'sleep 60 & echo $! > ../../child; wait; echo ' + stages.a.out + ' > out.txt'"}
        return workflow(echo('a', "'one'"),
                        stage('b', ['sh', '-c', waits], outputs={'out': {'path': 'out.txt', 'type': 'text'}}))

    def stopped(self, session, template, begun):
        faults = []

        def work():
            try:
                session.run(template, folder=self.path('run'))
            except Fault as fault:
                faults.append(fault.code)
        thread = threading.Thread(target=work)
        thread.start()
        self.until(begun)
        session.stop()
        thread.join(10)
        self.assertEqual((thread.is_alive(), faults), (False, ['RUN_STOPPED']))
        return json.loads(self.read('run', 'run.json'))

    def test_a_stopped_run_ends_its_jobs_and_the_processes_they_started(self):
        with Session() as session:
            record = self.stopped(session, self.long(), lambda: os.path.exists(self.path('run', 'child'))
                                  and self.read('run', 'child').strip())
        self.assertEqual((record['status'], record['fault']['code'], record['summary']['run'], record['states']),
                         ('stopped', 'RUN_STOPPED', 1, [{'a': {'out': 'outputs/a/out.txt'}}]))
        self.until(lambda: self.gone(int(self.read('run', 'child'))))

    def test_a_stopped_run_ends_the_application_that_is_doing_a_job_and_the_session_goes_on(self):
        with Session() as session:
            jobs = self.path('run', 'jobs')
            record = self.stopped(session, workflow(kept('a', 'one', sleep=60)),
                                  lambda: os.path.isdir(jobs) and os.listdir(jobs))
            self.assertEqual((record['status'], session.workers), ('stopped', {}))
            again = session.run(workflow(kept('a', 'one')), folder=self.path('again'))
        self.assertEqual((again['status'], again['summary']['starts']), ('complete', 1))

    def test_an_interrupt_at_the_command_line_stops_the_run(self):
        pathlib.Path(self.path('template.json')).write_text(json.dumps(self.long()))
        source = str(pathlib.Path(__file__).resolve().parents[1] / 'src')
        process = subprocess.Popen(
            [sys.executable, '-m', 'schemaxis_core', 'run', self.path('template.json'), '--folder', self.path('run')],
            env={**os.environ, 'PYTHONPATH': source}, stdout=subprocess.PIPE, text=True)
        self.until(lambda: os.path.exists(self.path('run', 'child')) and self.read('run', 'child').strip())
        process.send_signal(signal.SIGINT)
        printed = process.communicate(timeout=10)[0]
        self.assertEqual((process.returncode, json.loads(printed)[0]['code']), (1, 'RUN_STOPPED'))
        self.assertEqual(json.loads(self.read('run', 'run.json'))['status'], 'stopped')
        self.until(lambda: self.gone(int(self.read('run', 'child'))))


class Lines(Command):
    """A stand-in for an adaptor with a selection: where `line` is "all" there is one job for
    each line of the file `in.txt`, known before the run where the output handed over as
    that file declares its `times`."""

    version = 'test.lines/1'

    def check(self, document, location):
        super().check({key: value for key, value in document.items() if key != 'line'}, location)

    def selections(self, document, location, facts):
        if document.get('line') != 'all':
            return []
        declared = [facts(*need[1:]) for need in document['inputs']['in.txt'].needs if need[0] == 'output']
        return [('/line', 'line', declared[0].get('times'))]

    def selected(self, document, base, location):
        with open(document['inputs']['in.txt'], encoding='utf-8') as handle:
            return {'/line': [int(line) for line in handle]}


register(Lines())


def lines(count, **facts):
    """A workflow whose first stage writes a file of three lines, starting at n, for each n,
    and whose second stage is asked for every line of it."""
    return workflow(
        stage('a', ['sh', '-c', {'$expr': "'seq ' + text(n) + ' ' + text(n + 2) + ' > out.txt'"}],
              outputs={'out': {'path': 'out.txt', 'type': 'text', **facts}}),
        {'id': 'b', 'document': {
            'version': Lines.version, 'line': 'all', 'inputs': {'in.txt': {'$artifact': 'a', 'name': 'out'}},
            'command': ['sh', '-c', 'echo "$0 after $(head -1 in.txt)" > out.txt', {'$document': '../line'}],
            'outputs': {'out': {'path': 'out.txt', 'type': 'text'}}}},
        stage('c', ['sh', '-c', 'sed s/$/!/ in.txt > out.txt'], inputs={'in.txt': {'$artifact': 'b', 'name': 'out'}},
              outputs={'out': {'path': 'out.txt', 'type': 'text'}}), settings={'n': series(*count)})


class Selections(Folder):
    """Layer 1: an adaptor's selection is a sweep inside its stage, whose length may arrive late."""

    def test_a_length_that_arrives_late_is_taken_when_the_inputs_of_the_stage_exist(self):
        checked = plan(lines([1, 5]))
        self.assertEqual((checked.states, checked.pending, checked.to_dict()['sweeps'][-1]['length']),
                         (2, {'b', 'c'}, None))
        record = run(lines([1, 5]), folder=self.path('run'))
        self.assertEqual(record['summary'], {**record['summary'], 'states': 6, 'jobs': 14, 'run': 14, 'linked': 0})
        self.assertEqual([sweep['length'] for sweep in record['plan']['sweeps']], [2, 3])
        self.assertEqual(sorted(os.listdir(self.path('run', 'outputs', 'c'))), [
            f'out__n_{n}__line_{line}.txt' for n in (1, 5) for line in (1, 2, 3)])
        self.assertEqual(self.output(record, 5, 'c'), '3 after 5!\n')
        self.assertEqual(sorted(job['states'] for job in record['jobs'].values() if job['stage'] == 'a'),
                         [[0, 2, 4], [1, 3, 5]])
        single = lines([1])
        single['stages'][1]['document']['line'] = 3
        self.assertEqual(compare(record, run(single, folder=self.path('alone')), [(4, 0)]), [])

    def test_a_length_that_an_earlier_stage_declares_is_known_before_the_run(self):
        checked = plan(lines([1, 5], times=[7, 8]))
        self.assertEqual((checked.states, len(checked.jobs), checked.pending), (4, 10, set()))
        self.assertEqual(checked.jobs[checked.job_of[3, 1]].values, [{'n': 5, 'line': 8}])

    def test_a_length_that_arrives_late_and_cannot_be_taken_fails_the_run_then(self):
        with self.assertRaises(Fault) as raised:
            run({**lines([1]), 'maxStates': 2}, folder=self.path('run'))
        self.assertEqual(raised.exception.code, 'EXPANSION_TOO_LARGE')
        record = json.loads(self.read('run', 'run.json'))
        self.assertEqual((record['status'], record['summary']['run']), ('failed', 1))


class Kept(Adaptor):
    """A stand-in for an application that is kept open: Python itself."""

    inside = str(pathlib.Path(__file__).with_name('inside_fake.py'))

    def __init__(self, version, *flags):
        self.version, self.flags = version, flags

    def outputs(self, document, location):
        return {'out': {'path': 'out.txt', 'type': 'text'}}

    def levels(self, document, location):
        return [(document.get(part), level) for level, part in enumerate(('time', 'slice', 'camera'))]

    def shared_outputs(self, document):
        if document.get('share'):
            return document['text'], ['out']
        return super().shared_outputs(document)

    def locate(self, document=None):
        return {'program': sys.executable}


register(Kept('test.kept/1'))
register(Kept('test.other/1', '-B'))


def kept(identity, text, version='test.kept/1', memoryMB=None, **document):
    entry = {'id': identity, 'document': {'version': version, 'text': text, **document}}
    return {**entry, 'execution': {'memoryMB': memoryMB}} if memoryMB else entry


class Workers(Folder):
    """Layer 2, policy 5: an application is started once and stays open."""

    def test_inside_one_stage_the_adaptor_says_which_sweep_changes_least_often(self):
        template = workflow(kept('a', 'fixed', camera={'$expr': 'camera'}, slice={'$expr': 'cut + moved'},
                                 time={'$expr': 'time'}),
                            settings={'camera': series(1, 2), 'cut': series(1, 2), 'moved': series(1, 2),
                                      'time': series(1, 2)})
        checked = plan(template)
        names = [name for sweep in checked.order for name in checked.lookup.named[sweep]]
        changes = {name: sum(checked.position(before)[sweep] != checked.position(after)[sweep]
                             for before, after in zip(checked.sequence, checked.sequence[1:]))
                   for name, sweep in zip(names, checked.order)}
        self.assertEqual(changes, {'camera': 15, 'cut': 7, 'moved': 3, 'time': 1})

    def setUp(self):
        super().setUp()
        still = mock.patch('schemaxis_core.session.swapped', return_value=0)    # whatever else the machine is doing
        still.start()
        self.addCleanup(still.stop)

    def processes(self, run_folder):
        """The process and its count of jobs so far, for every job a run did itself."""
        return sorted(tuple(map(int, path.read_text().split()))
                      for path in pathlib.Path(self.path(run_folder, 'jobs')).glob('*/process.txt'))

    def test_worker_environment_belongs_to_its_session(self):
        template = workflow(kept('a', 'test', reportThreads=True))
        with mock.patch.dict(os.environ, OMP_NUM_THREADS='7'):
            with Session(worker_environment={'OMP_NUM_THREADS': '2'}) as first, Session() as second:
                for index, (session, expected) in enumerate(((first, '2'), (second, '7'), (first, '2'))):
                    result = session.run(template, folder=self.path(str(index)))
                    self.assertEqual(self.output(result, 0, 'a').strip(), expected)
                    self.assertEqual(os.environ['OMP_NUM_THREADS'], '7')

    def test_shared_data_respects_the_stage_run_data_key_and_copy_policy(self):
        for copy in (False, True):
            stages = [kept(name, {'$expr': 'text(n)'}, camera={'$expr': 'angle'}, share=True, label=name)
                      for name in ('a', 'b')]
            template = workflow(*stages, settings={'n': series(1, 2), 'angle': series(1, 2)},
                                execution={'copyOutputs': copy})
            with Session() as session:
                for attempt in range(2):
                    folder = self.path(f'{copy}-{attempt}')
                    result = session.run(template, folder=folder)
                    self.assertEqual(result['status'], 'complete', result.get('fault'))
                    jobs = result['jobs']
                    reused = [job for job in jobs.values() if 'reusedOutputs' in job]
                    self.assertEqual(len(reused), 4)
                    for job in reused:
                        first = jobs[job['reusedOutputs']['out']]
                        self.assertEqual(first['stage'], job['stage'])
                        self.assertEqual(job['bytesWritten'], 0)
                        original = pathlib.Path(folder, first['outputs']['out']['path'])
                        current = pathlib.Path(folder, job['outputs']['out']['path'])
                        self.assertEqual(current.read_bytes(), original.read_bytes())
                        self.assertEqual(current.samefile(original), not copy)

    def test_one_start_serves_every_job_and_the_next_run(self):
        template = workflow(kept('a', {'$expr': 'text(n)'}), kept('b', {'$expr': "text(n) + '!'"}),
                            settings={'n': series(1, 2, 3, 1)})
        with Session() as session:
            together = session.run(template, folder=self.path('together'))
            again = session.run(template, parameters(n=4), folder=self.path('again'))
        self.assertEqual(together['summary'], {**together['summary'], 'jobs': 6, 'run': 6, 'starts': 1})
        self.assertEqual(again['summary'], {**again['summary'], 'run': 2, 'starts': 0})   # both new: n is 4
        seen = self.processes('together') + self.processes('again')
        self.assertEqual((len({process for process, _ in seen}), [count for _, count in seen]), (1, list(range(1, 9))))
        alone = 0
        for state, value in enumerate([1, 2, 3, 1]):
            single = run(template, parameters(n=value), self.path(f'alone{state}'))
            alone += single['summary']['starts']
            self.assertEqual(compare(together, single, [(state, 0)]), [])
        self.assertEqual(alone, 4)
        self.assertEqual(self.output(together, 2, 'b'), '3!\n')

    def test_a_path_in_a_document_starts_from_the_base_of_its_run(self):
        for place, word in (('here', 'one'), ('there', 'two')):
            os.makedirs(self.path(place))
            pathlib.Path(self.path(place, 'given.txt')).write_text(word + '\n')
        with Session() as session:
            template = workflow(kept('a', 'unused', read='given.txt'))
            found = [self.output(session.run(template, folder=self.path('run' + place), base=self.path(place)), 0, 'a')
                     for place in ('here', 'there')]
        self.assertEqual(found, ['one\n', 'two\n'])

    def test_a_failure_after_earlier_jobs_is_tried_once_in_a_fresh_application(self):
        template = workflow(kept('a', 'first'), kept('b', 'second', fragile=True))
        with self.assertLogs('schemaxis', 'DEBUG') as logged:
            record = run(template, folder=self.path('run'))
        summary = record['summary']
        self.assertEqual((summary['run'], summary['starts'], summary['warnings']), (2, 2, []))
        self.assertIn('trying once in a fresh application', logged.output[0])
        self.assertEqual(self.output(record, 0, 'b'), 'second\n')
        with self.assertRaises(Fault) as raised:
            run(workflow(kept('a', 'first'), kept('b', 'second', fail=True)), folder=self.path('failing'))
        self.assertEqual(raised.exception.code, 'JOB_FAILED')
        self.assertIn('this job always fails', raised.exception.observed['tail'])

    def test_an_idle_application_is_closed_when_memory_is_short(self):
        def starts(memory):
            template = workflow(kept('a', 'one', holdMB=64, memoryMB=64),
                                kept('b', 'two', 'test.other/1', holdMB=64, memoryMB=64),
                                kept('c', 'three', memoryMB=64), execution={'maxWorkers': 1, 'memoryMB': memory})
            return run(template, folder=self.path(f'run{memory}'))['summary']
        self.assertEqual((starts(1000)['starts'], starts(1000 + 1)['warnings']), (2, []))
        with self.assertLogs('schemaxis', 'WARNING') as logged:
            short = starts(100)
        self.assertEqual((short['starts'], len(short['warnings']), len(logged.output)), (3, 2, 1))
        self.assertIn('needed again later', short['warnings'][0])
        self.assertIn('1 time(s) an application was closed while still needed', short['warnings'][1])
        self.assertIn('memory budget of 100 MB', short['warnings'][1])

    def test_an_idle_application_lets_go_of_what_it_can_make_again_before_it_is_closed(self):
        template = workflow(kept('a', 'one', deriveMB=64, memoryMB=64),
                            kept('b', 'two', 'test.other/1', holdMB=64, memoryMB=64),
                            kept('c', 'three', memoryMB=64), execution={'maxWorkers': 1, 'memoryMB': 100})
        with self.assertLogs('schemaxis', 'WARNING'):
            summary = run(template, folder=self.path('run'))['summary']
        self.assertEqual((summary['starts'], len(summary['warnings'])), (2, 1))
        self.assertRegex(summary['warnings'][0], r'let go of 6\d MB that it can make again')
        self.assertEqual(sorted(count for _, count in self.processes('run')), [1, 1, 2])  # a and c in one process

    def test_without_a_memory_budget_the_machine_s_own_memory_is_the_budget(self):
        physical = os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE') // (1 << 20)
        self.assertEqual(plan(workflow(kept('a', 'one'))).budget['memoryMB'], physical)
        self.assertEqual(plan(workflow(kept('a', 'one'), execution={'memoryMB': 8})).budget['memoryMB'], 8)
        plan(workflow(kept('a', 'one', memoryMB=physical * 2)))     # an estimate above it is not refused
        with self.assertRaises(Fault) as raised:
            plan(workflow(kept('a', 'one', memoryMB=9), execution={'memoryMB': 8}))
        self.assertEqual(raised.exception.code, 'JOB_EXCEEDS_BUDGET')

    def test_swapping_by_the_machine_during_a_run_is_a_warning(self):
        with mock.patch('schemaxis_core.session.swapped', side_effect=[0, 300 << 20]):
            with self.assertLogs('schemaxis', 'WARNING'):
                warnings = run(workflow(kept('a', 'one')), folder=self.path('run'))['summary']['warnings']
        self.assertIn('moved 300 MB to or from swap', warnings[0])

    def test_a_job_with_nothing_running_beside_it_starts_whatever_the_budget(self):
        template = workflow(kept('a', 'one'), kept('c', 'three'), execution={'maxWorkers': 1, 'memoryMB': 1})
        self.assertEqual(run(template, folder=self.path('run'))['summary']['run'], 2)


@unittest.skipUnless(shutil.which('m4') and shutil.which('xxd'), 'R1 needs m4 and xxd')
class ReferenceWorkflow1(Folder):
    """R1: a console command swept over a table, feeding later commands."""

    def load(self, name):
        with open(R1 / name, encoding='utf-8') as handle:
            return json.load(handle)

    def test_same_results_as_every_state_run_on_its_own_with_fewer_starts(self):
        template, values = self.load('template.json'), self.load('parameters.json')
        together = run(template, values, self.path('together'), base=R1)
        alone = 0
        for state, (height, width) in enumerate([(5, 2), (7, 3), (5, 2)]):
            single = run(template, parameters(height=height, width=width), self.path(f'alone{state}'), base=R1)
            alone += single['summary']['run']
            self.assertEqual(compare(together, single, [(state, 0)]), [])
        self.assertEqual(self.output(together, 1, 'make', 'text'), 'box height 7 width 3\n')
        self.assertEqual(sorted(os.listdir(self.path('together', 'outputs', 'make'))),
                         ['box__height_5__width_2.txt', 'box__height_7__width_3.txt'])
        self.assertEqual((alone, together['summary']['run']), (15, 8))

    def test_command_line(self):
        arguments = [str(R1 / 'template.json'), str(R1 / 'parameters.json')]
        with mock.patch('sys.stdout'):
            self.assertEqual(main(['check', *arguments]), 0)
            self.assertEqual(main(['run', *arguments, '--folder', self.path('run')]), 0)
        self.assertTrue(os.path.exists(self.path('run', 'outputs', 'dump', 'box__height_5__width_2.hex')))

    def test_command_line_version(self):
        with mock.patch('importlib.metadata.version', return_value='9.8.7'), \
                mock.patch('sys.stdout') as output, self.assertRaises(SystemExit) as ended:
            main(['--version'])
        self.assertEqual(ended.exception.code, 0)
        self.assertEqual(''.join(call.args[0] for call in output.write.call_args_list),
                         'schemaxis 9.8.7 (schemaxis-core 9.8.7, schemaxis-adaptors 9.8.7)\n')


if __name__ == '__main__':
    unittest.main()
