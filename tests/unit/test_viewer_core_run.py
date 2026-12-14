# Copyright (C) 2026 David L. F. Gaden. SPDX-License-Identifier: Apache-2.0
"""The viewer on a run folder written by the new core: what its jobs published, each once,
a folder as one publication, with every set of sweep values it is the result for and the
run's state; nothing from the jobs' working folders, even when the record is incomplete."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from schemaxis_viewer.__main__ import make_server
from schemaxis_viewer.library import LocalLibrary, run_folder

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((ROOT/'tests'/'fixtures'/'viewer-run-records.json').read_text())
CASES, SUSPECTS = FIXTURE['cases'], FIXTURE['suspects']
sys.path[:0] = [str(ROOT/'core'/'src'), str(ROOT/'adaptors'/'src')]

from schemaxis_core import Fault, Session, register  # noqa: E402
from schemaxis_adaptors.paraview import ParaView  # noqa: E402


def values(*given):
    return {'$analytic': {'type': 'values', 'values': list(given)}}


def command(identity, script, *words):
    return {'id': identity, 'document': {'version': 'schemaxis.command/1',
                                         'command': [sys.executable, '-c', script, *words],
                                         'outputs': {'out': {'path': 'out.txt', 'type': 'text'}}}}


CUT = {'version': 'schemaxis.workflow/2', 'settings': {'position': 0}, 'definitions': {'normal': [1, 0, 0]},
       'stages': [{'id': 'view', 'document': {
           'version': 'schemaxis/1',
           'nodes': [{'id': 'data', 'filter': 'wavelet'},
                     {'id': 'cut', 'filter': 'slice', 'inputs': {'input': 'data'},
                      'options': {'origin': [{'$expr': 'position'}, 0, 0], 'normal': {'$expr': 'normal'}}},
                     {'id': 'sum', 'filter': 'integrate', 'inputs': {'input': 'cut'}}],
           'scenes': [{'id': 'picture', 'geometry': ['cut']}]}}]}
SWEPT = {'version': 'schemaxis.parameters/1', 'settings': {'position': values(-6, -1, 3)},
         'definitions': {'normal': values([1, 1, 0], [1, 2, 0])}}


def missing():
    try:
        ParaView().locate()
    except Fault as fault:
        return fault.message


def listed(folder):
    library = LocalLibrary()
    identity = library.register([folder])
    return library.collections[identity]['info'], library.records(identity, '/'), library.sources(identity)


def rows(records):
    """Every row the viewer lists, as a sorted list, so that a doubled row stays doubled."""
    return sorted(((row['relativePath'], row.get('output'), row.get('kind'), row.get('describes'))
                   for row in records), key=lambda row: tuple(value or '' for value in row))


class Folder(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.folder = self.root/'run'

    def write(self, path, text='x'):
        (self.folder/path).parent.mkdir(parents=True, exist_ok=True)
        (self.folder/path).write_text(text)

    def make(self, case):
        for path in case['files']:
            self.write(path)
        for path in case.get('folders', []):
            (self.folder/path).mkdir(parents=True, exist_ok=True)
        self.write('run.json', case['text'] if 'text' in case else json.dumps(case['record']))


class RecordCases(Folder):
    """The cases the browser's reading of a dropped run is also tested on."""

    def test_each_case_gives_the_state_and_publications_the_browser_gives(self):
        for index, case in enumerate(CASES):
            with self.subTest(case['name']):
                self.folder = self.root/f'run{index}'
                self.make(case)
                found = run_folder(self.folder)
                self.assertEqual(None if found is None else {'state': found[0], 'publications': found[1]},
                                 case['expected'])

    def test_the_inventory_lists_publications_and_their_metadata_never_jobs_inputs_or_the_record(self):
        self.make(CASES[0])
        info, records, sources = listed(self.folder)
        self.assertEqual(info['kind'], 'run')
        picture = 'outputs/view/picture__n_-2__shape_0.png'
        self.assertEqual(rows(records), [
            ('outputs/mesh/case__height_5', 'case', 'folder', None),
            (picture, 'picture', None, None),
            (picture + '.metadata.json', None, None, picture)])
        case, = [row for row in records if row.get('kind') == 'folder']
        self.assertEqual((case['files'], case['size'], case['sweepValues']), (2, 2, [{'height': 5}]))
        image, = [row for row in records if row['relativePath'] == picture]
        self.assertEqual(image['sweepValues'], [{'n': -2, 'shape': [[1, 2], [3]]}, {'n': 2, 'shape': [[4], [5, 6]]}])
        self.assertEqual(image['properties'], {'n': -2, 'shape': 0})
        self.assertEqual(sources, [{'root': '1-run', 'label': 'run', 'folders': [], 'run': CASES[0]['expected']['state']}])

    def test_a_folder_publication_is_not_served_as_a_file(self):
        self.make(CASES[0])
        library = LocalLibrary()
        identity = library.register([self.folder])
        index, = [row['id'] for row in library.collections[identity]['records'] if row.get('kind') == 'folder']
        with self.assertRaises(KeyError):
            library.file(identity, index)

    def test_a_folder_that_is_not_a_run_is_listed_whole(self):
        self.write('jobs/view-a/picture.png')
        self.write('run.json', json.dumps({'version': 'something else'}))
        info, records, _ = listed(self.folder)
        self.assertEqual((info['kind'], rows(records)),
                         ('collection', [('jobs/view-a/picture.png', None, None, None),
                                         ('run.json', None, None, None)]))

    def test_a_record_that_is_a_link_is_not_followed(self):
        self.write('jobs/view-a.log')
        (self.root/'elsewhere.json').write_text(json.dumps(CASES[0]['record']))
        (self.folder/'run.json').symlink_to(self.root/'elsewhere.json')
        self.assertIsNone(run_folder(self.folder))


class OversizedRecords(Folder):
    """A run.json over the size the viewer reads is not read: the folder is an ordinary
    one, listed whole (threshold made small)."""

    def test_a_run_json_too_large_to_read_leaves_the_folder_ordinary(self):
        from schemaxis_viewer import runs
        self.write('jobs/a.txt')
        self.write('outputs/a.txt')
        self.write('run.json', json.dumps(CASES[0]['record'], indent=1))
        with mock.patch.object(runs, 'LIMIT', 16):
            self.assertIsNone(run_folder(self.folder))
            _, records, _ = listed(self.folder)
        self.assertEqual([row[0] for row in rows(records)], ['jobs/a.txt', 'outputs/a.txt', 'run.json'])


class ClassicServer(Folder):
    def test_the_classic_interface_is_served_the_explorer_module_that_reads_runs_and_no_other(self):
        from urllib.error import HTTPError
        from urllib.request import urlopen
        from schemaxis_viewer import CLASSIC_ROOT, WEB_ROOT
        server = make_server([], web_root=CLASSIC_ROOT)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            self.assertEqual(urlopen(server.viewer_url + 'runs.mjs').read(), (WEB_ROOT/'runs.mjs').read_bytes())
            with self.assertRaises(HTTPError):
                urlopen(server.viewer_url + 'collection.mjs')
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)


class IncompleteRecords(Folder):
    """A record with parts missing neither stops the viewer or Studio from
    starting nor lists anything the record does not prove was published."""

    def damaged(self):
        for case in CASES:
            if case['expected'] is not None and case['expected']['state']['problem']:
                yield case

    def test_the_standalone_viewer_starts_and_lists_only_outputs(self):
        for index, case in enumerate(self.damaged()):
            with self.subTest(case['name']):
                self.folder = self.root/f'run{index}'
                self.make(case)
                server = make_server([self.folder])
                try:
                    identity = next(iter(server.library.collections))
                    paths = sorted(row['relativePath'] for row in server.library.collections[identity]['records'])
                    state = server.library.sources(identity)[0]['run']
                finally:
                    server.server_close()
                proven = sorted(path for entry in case['expected']['publications']
                                for path in (entry['publication'], entry['metadata']) if path)
                self.assertEqual(paths, proven)
                self.assertEqual(state, case['expected']['state'])

    def test_studio_results_register_every_run_beside_a_damaged_one(self):
        from schemaxis.studio_results import StudioResults
        good, cut = self.root/'good', self.root/'cut'
        damaged = next(case for case in CASES if case['name'].startswith('a record without jobs'))
        for folder, case in ((good, CASES[0]), (cut, damaged)):
            self.folder = folder
            self.make(case)
        app = mock.Mock()
        app.session.workspace = self.root/'workspace'
        app.session._state = {'documents': {}}
        app.lock, app.job_lock = threading.Lock(), threading.Lock()
        app.jobs = {name: {'status': 'succeeded', 'result': {'directory': str(folder)}, 'label': name}
                    for name, folder in (('cut', cut), ('good', good))}
        results = StudioResults(app)
        library = results.refresh()
        self.assertEqual(results.warnings, [])
        self.assertEqual(sorted(library.collections), ['job-cut', 'job-good'])
        self.assertEqual(library.collections['job-cut']['records'], [])
        self.assertEqual(library.sources('job-cut')[0]['run']['problem'],
                         'the record lists no jobs, so no publication can be shown')
        self.assertEqual(len(library.collections['job-good']['records']), 3)


def record(outputs, status='complete'):
    """A record of one job in stage s that published `outputs` (name: output entry)."""
    return {'version': 'schemaxis.run/1', 'status': status,
            'plan': {'jobs': [{'id': 'a', 'stage': 's', 'properties': {}, 'sweepValues': [{}]}]},
            'jobs': {'a': {'stage': 's', 'outputs': outputs}}}


class WhatTheRecordNames(Folder):
    """Whatever a record names as published is listed, whatever its name."""

    def test_a_publication_that_is_also_the_metadata_of_another_keeps_both_roles(self):
        report, about = 'outputs/s/report.txt', 'outputs/s/report.txt.metadata.json'
        self.write(report)
        self.write(about, '{}')
        self.write('run.json', json.dumps(record({'report': {'published': report, 'metadata': about},
                                                  'descriptor': {'published': about}})))
        _, records, _ = listed(self.folder)
        self.assertEqual(rows(records), [(report, 'report', None, None), (about, None, None, report),
                                         (about, 'descriptor', None, None)])

    def test_a_publication_under_an_output_index_folder_is_listed(self):
        curve = 'outputs/s/.output-index/curve.csv'
        self.write(curve)
        self.write('run.json', json.dumps(record({'curve': {'published': curve}})))
        _, records, _ = listed(self.folder)
        self.assertEqual(rows(records), [(curve, 'curve', None, None)])


class ReadAgain(Folder):
    """A run that was not over is read again when its collection is asked for again, as
    Recent does; one that was over is not."""

    def test_a_run_reopened_after_it_finished_shows_what_it_finished_with(self):
        first, second = 'outputs/s/first.txt', 'outputs/s/second.txt'
        self.write(first)
        going = record({'first': {'published': first}}, 'running')
        self.write('run.json', json.dumps(going))
        library = LocalLibrary()
        identity = library.register([self.folder])
        self.assertEqual([row['relativePath'] for row in library.records(identity, '/')], [first])
        self.write(second)
        self.write('run.json', json.dumps(record({'first': {'published': first}, 'second': {'published': second}})))
        self.assertEqual([row['relativePath'] for row in library.records(identity, '/')], [first, second])
        self.assertEqual(library.sources(identity)[0]['run']['status'], 'complete')
        self.write('run.json', json.dumps(going))
        self.assertEqual(len(library.records(identity, '/')), 2)


class Suspects(Folder):
    """A folder whose run.json cannot be read as a run record is listed whole; where it
    looks like a run of the core that went wrong, its source says what was found."""

    def test_each_folder_is_listed_whole_and_marked_only_where_there_are_signs(self):
        for index, case in enumerate(SUSPECTS):
            files, signs = case['files'], case['signs']
            with self.subTest(case['name']):
                self.folder = self.root/f'folder{index}'
                for path, text in files.items():
                    self.write(path, text)
                info, records, sources = listed(self.folder)
                self.assertEqual((info['kind'], sorted(row['relativePath'] for row in records)),
                                 ('collection', sorted(files)))
                self.assertEqual(sources[0].get('suspect'), [{'folder': self.folder.name, 'signs': signs}] if signs else None)

    def test_a_run_is_never_marked(self):
        self.write('jobs/a.log')
        self.write('run.json.part', '{')
        self.write('run.json', json.dumps(record({})))
        self.assertNotIn('suspect', listed(self.folder)[2][0])


class RunsMadeByTheCore(unittest.TestCase):
    """Console commands only: no application needed."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_a_run_that_is_going_opens_with_what_has_finished_and_says_running(self):
        marker = self.root/'release'
        template = {'version': 'schemaxis.workflow/2', 'stages': [
            command('first', "import pathlib, time; time.sleep(.5); pathlib.Path('out.txt').write_text('first')"),
            command('second', "import pathlib, sys, time\nwhile not pathlib.Path(sys.argv[1]).exists(): "
                    "time.sleep(.02)\npathlib.Path('out.txt').write_text('second')", str(marker))]}
        folder = self.root/'run'
        session = Session()
        worker = threading.Thread(target=session.run, args=(template, None, str(folder)), kwargs={'base': str(self.root)})
        worker.start()
        try:
            deadline = time.monotonic() + 30
            record = {}
            while time.monotonic() < deadline and len(record.get('jobs', {})) < 1:
                time.sleep(0.02)
                try:
                    record = json.loads((folder/'run.json').read_text())
                except (OSError, ValueError):
                    record = {}
            self.assertEqual(record['status'], 'running')
            _, records, sources = listed(folder)
            self.assertEqual(rows(records), [('outputs/first/out.txt', 'out', None, None)])
            state = sources[0]['run']
            self.assertEqual((state['status'], state['finished'], state['planned']), ('running', 1, 2))
            self.assertRegex(state['written'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        finally:
            marker.write_text('')
            worker.join(30)
            session.close()
        _, records, sources = listed(folder)
        self.assertEqual(rows(records), [('outputs/first/out.txt', 'out', None, None),
                                         ('outputs/second/out.txt', 'out', None, None)])
        self.assertEqual(sources[0]['run']['status'], 'complete')

    def test_an_output_shared_by_states_carries_every_set_of_sweep_values_it_is_the_result_for(self):
        template = {'version': 'schemaxis.workflow/2', 'settings': {'n': 0, 'm': 0}, 'stages': [
            command('product', "import pathlib, sys; pathlib.Path('out.txt').write_text(sys.argv[1])",
                    {'$expr': 'text(n * m)'})]}
        parameters = {'version': 'schemaxis.parameters/1', 'settings': {'n': values(-2, 2), 'm': values(-3, 3)}}
        with Session() as session:
            record = session.run(template, parameters, str(self.root/'run'), base=str(self.root))
        self.assertEqual(record['summary']['states'], 4)
        _, records, _ = listed(self.root/'run')
        found = sorted((row['relativePath'], sorted((one['n'], one['m']) for one in row['sweepValues']))
                       for row in records)
        self.assertEqual([sets for _, sets in found], [[(-2, -3), (2, 3)], [(-2, 3), (2, -3)]])
        self.assertEqual(len(found), len({path for path, _ in found}))


@unittest.skipIf(missing(), missing())
class RunMadeInParaView(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        register(ParaView())

    def test_each_output_once_with_its_sweep_values_and_images_described_in_space(self):
        caches = {'XDG_CACHE_HOME': self.folder/'cache', 'OPTIX_CACHE_PATH': self.folder/'optix', 'TMPDIR': self.folder/'tmp'}
        for path in caches.values():
            path.mkdir()
        with mock.patch.object(tempfile, 'tempdir', str(self.folder/'tmp')), \
                mock.patch.dict(os.environ, {name: str(path) for name, path in caches.items()}), Session() as session:
            record = session.run(CUT, SWEPT, self.folder/'run')
        self.assertEqual(record['summary']['states'], 6)
        info, records, sources = listed(self.folder/'run')
        self.assertEqual((info['kind'], sources[0]['run']['status']), ('run', 'complete'))
        expected, swept = [], {}
        for position in (-6, -1, 3):
            for normal, written in (([1, 1, 0], 'list_1_1_0'), ([1, 2, 0], 'list_1_2_0')):
                for output, extension in (('picture', 'png'), ('sum', 'csv')):
                    path = f'outputs/view/{output}__position_{position}__normal_{written}.{extension}'
                    expected.append((path, output, None, None))
                    swept[path] = [{'position': position, 'normal': normal}]
                    if extension == 'png':
                        expected.append((path + '.metadata.json', None, None, path))
        self.assertEqual(rows(records), sorted(expected))
        for row in records:
            if 'output' in row:
                self.assertEqual(row['sweepValues'], swept[row['relativePath']])
            if 'describes' in row:
                metadata = json.loads((self.folder/'run'/row['relativePath']).read_text())
                self.assertEqual(len(metadata['spatial']['corners']), 4)
                self.assertEqual(metadata['artifact']['file'], row['describes'].rsplit('/', 1)[1])


if __name__ == '__main__':
    unittest.main()
