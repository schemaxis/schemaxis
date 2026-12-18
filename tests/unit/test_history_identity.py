# Copyright (C) 2026 David L. F. Gaden.
"""Stable authored-history identities, typed provenance, batches and continuity barriers."""
import copy
import json
import tempfile
import threading
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from schemaxis import history_identity as h
from schemaxis.core.faults import SchemaxisError
from schemaxis.storage import digest, encoded, atomic, AtomicPublicationError
from test_durable_identity import Graph, GraphClient


def document():
    return {'version': 'schemaxis/1', 'nodes': [
        {'id': 'mesh', 'filter': 'readPLY', 'options': {'files': ['a.ply']}},
        {'id': 'skin', 'filter': 'shrink', 'inputs': {'input': 'mesh'}, 'options': {'factor': 0.5}},
        {'id': 'skin2', 'filter': 'shrink', 'inputs': {'input': 'mesh'}, 'options': {'factor': 0.6}}],
        'scenes': [{'id': 'main', 'visible': {'skin': {}}, 'geometry': ['skin']}]}


def workflow(version=None):
    body = {'version': 'schemaxis.workflow/1', 'settings': {'keep': 3},
            'operations': [{'id': 'mesh', 'document': document()}, {'id': 'peer', 'document': document()}]}
    if version == 1:
        return {'version': 'schemaxis.workflow-design/1', 'workflow': body, 'connections': [], 'controllers': {}}
    if version == 2:
        from schemaxis import workflow_design
        return workflow_design.create(body)
    return body


@contextmanager
def changed_policy():
    """A legitimate catalogue upgrade changes the admitted identity authority digest."""
    from schemaxis.adaptors.paraview import filters
    catalogue = copy.deepcopy(filters.catalogue())
    catalogue['newHarmlessSibling'] = copy.deepcopy(catalogue['shrink'])
    with patch.object(filters, 'catalogue', return_value=catalogue):
        yield


def fault(test, code, call, *args, **kwargs):
    with test.assertRaises(SchemaxisError) as caught:
        call(*args, **kwargs)
    test.assertEqual(code, caught.exception.fault.code, caught.exception.fault.to_dict())
    return caught.exception.fault


class Recording(GraphClient):
    def __init__(self, worker):
        super().__init__(worker)
        self.requests = []

    def request(self, command, **args):
        self.requests.append(command)
        return super().request(command, **args)


class Base(unittest.TestCase):
    provider = 'paraview'
    initial = staticmethod(document)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = temp.name
        self.session = self.open()
        self.session._edit(self.initial(), None)

    def open(self, provider=None):
        from schemaxis.console_session import AdaptorConsoleSession
        session = AdaptorConsoleSession(self.directory, provider or self.provider)
        self.addCleanup(session.close)
        return session

    def reopen(self):
        self.session.close()
        self.session = self.open()
        return self.session

    @staticmethod
    def at(s):
        return s.active_document, s._record['revision'], s._record['vertex']['id']

    def path(self): return Path(self.directory) / 'session.json'

    def saved(self): return json.loads(self.path().read_text())

    def write(self, payload):
        payload['sha256'] = digest(payload['state'])
        self.path().write_bytes(encoded(payload))

    def active(self, payload):
        return payload['state']['documents'][payload['state']['activeDocument']]

    def batches(self, s=None):
        return {item['id']: item for item in (s or self.session).status()['history']['batches']}

    def assert_accounting(self, s=None):
        s = s or self.session
        for identity, record in s._state['documents'].items():
            self.assertEqual(h.record_bytes(record), s._history_size(identity))


class Helpers(unittest.TestCase):
    def test_metadata_validation_is_iterative_and_precedes_encoding(self):
        deep = []
        for _ in range(66): deep = [deep]
        for value, code in ((deep, 'HISTORY_METADATA_INVALID'), ({'x': float('nan')}, 'HISTORY_METADATA_INVALID'),
                            ({1: 'x'}, 'HISTORY_METADATA_INVALID'), (list(range(100001)), 'HISTORY_METADATA_LIMIT'),
                            ('x' * 40000, 'HISTORY_METADATA_LIMIT'), ({'x': object()}, 'HISTORY_METADATA_INVALID')):
            with self.subTest(code=code), patch('schemaxis.history_identity.encoded') as encoder:
                fault(self, code, h.check_json, value, 32768)
                encoder.assert_not_called()

    def ops(self, ops, registry=None, available=None, parent=None):
        parent = parent or document()
        registry = registry or h.empty()
        child, steps, minted = h.apply_ops(parent, None, ops, registry, available or set(registry['active']))
        edge = {'kind': 'typed', 'scope': {'operation': None}, 'steps': steps, 'side': []}
        h.check_edge(edge)
        return parent, child, edge, h.typed_effect(parent, child, edge, registry), minted

    def batch(self):
        return h.new_batch(document(), None, ['skin', 'skin2'], None, h.empty())

    def test_insert_delete_reinsert_and_last_step_wins(self):
        identity, registry = self.batch()
        first = registry['active'][identity]['members'][0]['member']
        node = {'id': 'skin', 'filter': 'shrink', 'inputs': {'input': 'mesh'}}
        _, child, edge, result, minted = self.ops([
            {'op': 'addNode', 'node': {'id': 'tmp', 'filter': 'shrink'}, 'batch': identity},
            {'op': 'removeNode', 'node': {'id': 'tmp'}},
            {'op': 'removeNode', 'node': {'member': first}},
            {'op': 'addNode', 'node': node, 'index': 1, 'batch': identity},
            {'op': 'setOption', 'node': {'id': 'skin2'}, 'key': 'factor', 'value': 0.7},
            {'op': 'removeOption', 'node': {'id': 'skin2'}, 'key': 'factor'},
            {'op': 'setOption', 'node': {'id': 'skin2'}, 'key': 'factor', 'value': 0.8},
            {'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'id', 'value': 'nested option keys are legal'},
            {'op': 'setInput', 'node': {'id': 'skin'}, 'port': 'filter', 'value': 'mesh'}], registry)
        members = result['active'][identity]['members']
        self.assertEqual([None, 'skin2', None, 'skin'], [m['node'] for m in members])
        self.assertNotEqual(first, members[3]['member'])
        self.assertEqual([m['member'] for m in members[2:]], [m['member'] for m in minted])
        self.assertEqual(0.8, child['nodes'][2]['options']['factor'])
        self.assertEqual('nested option keys are legal', child['nodes'][1]['options']['id'])

    def test_replay_refuses_unwitnessed_root_identity_and_option_changes(self):
        parent, child, edge, _, _ = self.ops([{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 1}])
        for name, change in (('root id', lambda c: c['nodes'][1].update(id='other')),
                             ('root filter', lambda c: c['nodes'][1].update(filter='clip')),
                             ('onVisit', lambda c: c['nodes'][1].update(onVisit={})),
                             ('unwitnessed option', lambda c: c['nodes'][2]['options'].update(factor=9)),
                             ('outside scope', lambda c: c.update(scenes=[])),
                             ('count', lambda c: c['nodes'].append({'id': 'x', 'filter': 'shrink'}))):
            forged = copy.deepcopy(child)
            change(forged)
            with self.subTest(name):
                fault(self, 'HISTORY_EDGE_REPLAY', h.typed_effect, parent, forged, edge, h.empty())
        moved = copy.deepcopy(edge)
        moved['steps'][0]['at'] = 2
        fault(self, 'HISTORY_EDGE_REPLAY', h.typed_effect, parent, child, moved, h.empty())

    def test_closed_operations_never_accept_caller_members_or_protected_side(self):
        identity, registry = self.batch()
        fault(self, 'HISTORY_OP_INVALID', self.ops, [{'op': 'addNode', 'node': {'id': 'x', 'filter': 'shrink'},
                                                      'batch': identity, 'member': h.mint()}], registry)
        fault(self, 'HISTORY_OP_INVALID', self.ops, [{'op': 'renameNode', 'node': {'id': 'skin'}}])
        for side in (['nodes'], ['version'], ['b', 'a']):
            fault(self, 'HISTORY_EDGE_INVALID', h.check_edge,
                  {'kind': 'typed', 'scope': {'operation': None}, 'steps': [], 'side': side})
        fault(self, 'HISTORY_MEMBER_UNAVAILABLE', self.ops, [{'op': 'addNode', 'node': {'id': 'x', 'filter': 'shrink'},
                                                              'batch': identity}], registry, {'other'})

    def test_starting_value_is_the_exact_first_node_without_id(self):
        value = document()
        value['nodes'][1].update(onVisit=['reset'], ownerField={'kept': [1, {'$expr': 'a + 1'}]})
        identity, registry = h.new_batch(value, None, ['skin', 'skin2'], None, h.empty())
        expected = {k: v for k, v in value['nodes'][1].items() if k != 'id'}
        self.assertEqual(expected, registry['active'][identity]['startingValue'])
        custom = {'filter': 'shrink', 'options': {'factor': {'$expr': 'later * 2'}}, 'unknownField': [1]}
        identity, registry = h.new_batch(document(), None, ['skin'], custom, h.empty())
        self.assertEqual(custom, registry['active'][identity]['startingValue'])
        for bad in ({'id': 'x', 'filter': 'shrink'}, {'filter': 'clip'}, []):
            fault(self, 'HISTORY_BATCH_INVALID', h.new_batch, document(), None, ['skin'], bad, h.empty())
        fault(self, 'HISTORY_BATCH_INVALID', h.new_batch, document(), None, ['mesh', 'skin'], None, h.empty())


class StableHistory(Base):
    def test_undo_redo_restore_the_same_vertex_and_branches_retire_redo(self):
        s = self.session
        first = s._record['vertex']['id']
        s.edit_typed([{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 0.9}], *self.at(s), ack='edit-1')
        second, revision = s._record['vertex']['id'], s._record['revision']
        self.assertEqual(first, s._record['vertex']['parent'])
        s.undo()
        self.assertEqual(first, s._record['vertex']['id'])
        s.redo()
        self.assertEqual((second, revision + 2), (s._record['vertex']['id'], s._record['revision']))
        s.undo()
        branch = s._record['vertex']['branch']
        s.edit_typed([{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 0.5}], *self.at(s))
        third = s._record['vertex']
        self.assertNotEqual(branch, third['branch'])
        self.assertEqual(document(), s.document)  # Equal content after ABA is still a distinct vertex.
        self.assertNotIn(third['id'], (first, second))
        self.assertEqual([{'vertex': second, 'revision': revision, 'ack': 'edit-1'}], s._record['retiredVertices'])
        self.assertEqual('retired', s.history_ack(s.active_document, 'edit-1')['state'])
        stale = fault(self, 'STALE_HISTORY_VERTEX', s.edit_typed,
                      [{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 1}],
                      s.active_document, s._record['revision'], second)
        self.assertEqual('retired', stale.observed['position'])
        self.assert_accounting()
        self.reopen()
        self.assertEqual(third, self.session._record['vertex'])

    def test_stale_revision_vertex_and_ack_refuse_without_mutation_or_replay(self):
        s = self.session
        ops = [{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 0.7}]
        s.edit_typed(ops, *self.at(s), ack='client:1')
        before, payload = copy.deepcopy(s._state), self.path().read_bytes()
        identity, revision, vertex = self.at(s)
        fault(self, 'STALE_REVISION', s.edit_typed, ops, identity, revision - 1, vertex)
        fault(self, 'STALE_HISTORY_VERTEX', s.edit_typed, ops, identity, revision, s._record['vertex']['parent'])
        held = fault(self, 'HISTORY_ACK_REUSED', s.edit_typed, ops, identity, revision, vertex, ack='client:1')
        self.assertEqual(('retained', vertex, 'current'), (held.observed['state'], held.observed['vertex'],
                                                            held.observed['position']))
        fault(self, 'HISTORY_ACK_INVALID', s.create_batch, ['skin'], identity, revision, vertex, ack='bad token!')
        found = s.history_ack(identity, 'client:1')
        self.assertEqual((vertex, revision, True), (found['vertex'], found['publishedRevision'],
                                                   found['position'] == 'current'))
        unknown = s.history_ack(identity, 'never')
        self.assertEqual('unknown', unknown['state'])
        self.assertIn('never proves', unknown['message'])
        self.assertEqual(before, s._state)
        self.assertEqual(payload, self.path().read_bytes())

    def test_typed_members_survive_rename_delete_and_never_rejoin_by_name(self):
        s = self.session
        created = s.create_batch(['skin', 'skin2'], *self.at(s))
        batch, members = created['batch'], [m['member'] for m in created['members']]
        s.rename('/nodes/1/id', 'hull', s.active_document, s._record['revision'])
        self.assertEqual(['hull', 'skin2'], [m['node'] for m in self.batches()[batch]['members']])
        s.edit_typed([{'op': 'addNode', 'node': {'id': 'skin', 'filter': 'shrink', 'inputs': {'input': 'mesh'}}}],
                     *self.at(s))
        s.edit_typed([{'op': 'removeNode', 'node': {'member': members[1]}}], *self.at(s))
        s.edit_typed([{'op': 'addNode', 'node': {'id': 'skin2', 'filter': 'shrink', 'inputs': {'input': 'mesh'}}}],
                     *self.at(s))
        self.assertEqual([[members[0], 'hull'], [members[1], None]],
                         [[m['member'], m['node']] for m in self.batches()[batch]['members']])
        fault(self, 'HISTORY_MEMBER_ABSENT', s.edit_typed,
              [{'op': 'setOption', 'node': {'member': members[1]}, 'key': 'factor', 'value': 1}], *self.at(s))
        registry = copy.deepcopy(s._record['batches'])
        s.patch([{'op': 'replace', 'path': '/nodes/0/options/files', 'value': ['b.ply']}],
                s.active_document, s._record['revision'])
        self.assertEqual(({}, [batch]), (s._record['batches']['active'], s._record['batches']['ended']))
        self.assertEqual([batch], s.status()['history']['retiredBatches'])
        s.undo()
        self.assertEqual(registry, s._record['batches'])
        s.edit_source(s._record['source'], s.active_document, s._record['revision'])
        self.assertEqual('raw', s.status()['history']['edge'])  # Identical text is still raw.
        self.assertEqual({}, s._record['batches']['active'])
        self.assert_accounting()

    def test_raw_invalid_source_save_and_legacy_commands(self):
        s = self.session
        s.edit_source('{"broken": ', s.active_document, s._record['revision'])
        self.assertTrue(s._record['diagnostics'])
        self.assertEqual('{"broken": ', s.draft()['source'])
        target = Path(self.directory) / 'draft.json'
        s.write_source(s.active_document, s._record['revision'], str(target))
        self.assertEqual('{"broken": ', target.read_text())
        fault(self, 'INVALID_DRAFT', s.create_batch, ['skin'], *self.at(s))
        s.undo()
        s.set('skin', 'factor', 0.3)
        self.assertEqual('typed', s.status()['history']['edge'])
        s.set('document', 'scenes', [])
        self.assertEqual(['scenes'], s._record['vertex']['edge']['side'])
        s.add('extra', 'shrink', {'factor': 0.1}, {'input': 'mesh'})
        self.assertEqual(('typed', ['scenes']), (s.status()['history']['edge'], s._record['vertex']['edge']['side']))
        s.remove('skin2')
        self.assertEqual('typed', s.status()['history']['edge'])
        self.reopen()
        self.assertEqual('typed', self.session.status()['history']['edge'])

    def test_legacy_hook_fallback_is_explicit_and_never_swallows_failures(self):
        s = self.session
        batch = s.create_batch(['skin', 'skin2'], *self.at(s))['batch']

        hook = s._hook

        def only_add(replacement):
            return lambda name, provider=None: replacement if name == 'add' else hook(name, provider)

        def rewiring(document, identity, operation, renderable):
            document['nodes'][1]['inputs']['input'] = identity
        with patch.object(s, '_hook', side_effect=only_add(rewiring)):
            s.add('extra', 'readPLY', {'files': ['b.ply']})
        view = s.status()['history']
        self.assertEqual(('raw', 'hook', [batch]), (view['edge'], view['reason'], view['retiredBatches']))
        s.undo()
        state = copy.deepcopy(s._state)

        def broken(*args): raise RuntimeError('adaptor hook failure')
        with patch.object(s, '_hook', side_effect=only_add(broken)), self.assertRaises(RuntimeError):
            s.add('extra', 'readPLY', {'files': ['b.ply']})
        with patch.object(h, 'DOCUMENT_BYTES', 1):
            fault(self, 'HISTORY_METADATA_LIMIT', s.set, 'skin', 'factor', 0.2)
        fault(self, 'INVALID_COMMAND', s.set, 'document', 'nodes', [])
        self.assertEqual(state, s._state)
        s.show('skin2')
        self.assertEqual(('raw', 'hook'), (s.status()['history']['edge'], s.status()['history']['reason']))

    def test_yaml_comments_and_expressions_survive_typed_edits(self):
        from schemaxis.core.yaml_documents import dump
        s = self.session
        value = document()
        value['nodes'][2]['options']['factor'] = {'$expr': 'extents(mesh).deltaX * 0.5'}
        try:
            s.edit_source('# retained human comment\n' + dump(value), s.active_document, s._record['revision'], 'yaml')
        except SchemaxisError as error:
            if error.fault.code == 'YAML_UNAVAILABLE': self.skipTest('YAML extra unavailable')
            raise
        s.edit_typed([{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 0.25}], *self.at(s))
        self.assertTrue(s._record['source'].startswith('# retained human comment'))
        self.assertEqual(value['nodes'][2], s.document['nodes'][2])

    def test_new_document_and_studio_duplicate_start_fresh_roots(self):
        from schemaxis.studio_documents import document_request
        s = self.session
        s.create_batch(['skin'], *self.at(s))
        s.rename('/nodes/1/id', 'hull', s.active_document, s._record['revision'])
        app = types.SimpleNamespace(session=s, job_lock=threading.Lock(), lock=threading.Lock(), busy=False,
                                    refresh_snapshot=lambda: None, document=lambda identity: identity)
        original = s.active_document
        duplicate = document_request(app, {'action': 'duplicate', 'id': original, 'revision': s._record['revision']})
        record = s._state['documents'][duplicate]
        self.assertEqual((None, {'kind': 'root'}, h.empty()), (record['vertex']['parent'], record['vertex']['edge'],
                                                               record['batches']))
        self.assertNotIn('identityTransition', record)
        self.assertEqual(s._state['documents'][original]['document'], record['document'])
        self.assertIn('identityTransition', s._state['documents'][original])
        s.new('Fresh', 'paraview')
        self.assertEqual({'kind': 'root'}, s._record['vertex']['edge'])
        self.assert_accounting()
        with patch.object(h, 'WORKSPACE_BYTES', sum(s._history_size(d) for d in s._state['documents'])):
            before = copy.deepcopy(s._state)
            with patch.object(s, '_commit') as commit:
                fault(self, 'HISTORY_METADATA_LIMIT', document_request, app,
                      {'action': 'duplicate', 'id': original, 'revision': s._state['documents'][original]['revision']})
                fault(self, 'HISTORY_METADATA_LIMIT', s.new, 'Too much', 'paraview')
                commit.assert_not_called()
            self.assertEqual(before, s._state)


class Budgets(Base):
    def run_case(self, operation):
        """Return the exact accounted bytes after one publication in a fresh workspace."""
        s = self.session
        s.create_batch(['skin', 'skin2'], *self.at(s), ack='a')
        before = s._history_size(s.active_document)
        operation(s)
        return before, s._history_size(s.active_document)

    def cases(self):
        typed = lambda s: s.edit_typed([{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 0.1}],
                                       *self.at(s), ack='b')
        metadata = lambda s: s.create_batch(['mesh'], *self.at(s), ack='b')
        raw = lambda s: s.patch([{'op': 'replace', 'path': '/nodes/1/options/factor', 'value': 0.1}],
                                s.active_document, s._record['revision'])
        return {'typed': typed, 'metadata': metadata, 'raw': raw}

    def test_exact_document_and_workspace_boundaries_for_every_publication_kind(self):
        for name, operation in self.cases().items():
            for limit in ('DOCUMENT_BYTES', 'WORKSPACE_BYTES'):
                with self.subTest(kind=name, limit=limit):
                    self.setUp()
                    _, exact = self.run_case(operation)
                    self.setUp()
                    s = self.session
                    s.create_batch(['skin', 'skin2'], *self.at(s), ack='a')
                    state, payload, runtime = copy.deepcopy(s._state), self.path().read_bytes(), copy.deepcopy(s._runtime)
                    with patch.object(h, limit, exact - 1), patch('schemaxis.authoring.replace') as staged:
                        fault(self, 'HISTORY_METADATA_LIMIT', operation, s)
                        staged.assert_not_called()
                    self.assertEqual((state, payload, runtime), (s._state, self.path().read_bytes(), s._runtime))
                    with patch.object(h, limit, exact):
                        operation(s)
                    self.assertEqual(exact, s._history_size(s.active_document))
                    self.assert_accounting()

    def test_raw_vertices_do_not_copy_retired_registries(self):
        s = self.session
        s.create_batch(['skin', 'skin2'], *self.at(s))
        sizes = []
        for value in (0.1, 0.2, 0.3):
            s.patch([{'op': 'replace', 'path': '/nodes/1/options/factor', 'value': value}],
                    s.active_document, s._record['revision'])
            sizes.append(h.snapshot_bytes(s._record))
        self.assertEqual(1, len(set(sizes)))


class Workflows(Base):
    provider = 'workflow'
    initial = staticmethod(workflow)

    def test_operation_scopes_are_independent_and_never_reattach_by_name(self):
        for version in (None, 1, 2):
            with self.subTest(version=version):
                self.directory = tempfile.mkdtemp(dir=self.directory)
                self.session = s = self.open('workflow-design' if version else 'workflow')
                s._edit(workflow(version), None, edge={'kind': 'raw', 'reason': 'document'})
                base = '/workflow' if version else ''
                mesh = s.create_batch(['skin', 'skin2'], *self.at(s), operation='mesh')['batch']
                peer = s.create_batch(['skin'], *self.at(s), operation='peer')['batch']
                s.edit_typed([{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 0.2}],
                             *self.at(s), operation='peer')
                s.rename(base + '/operations/0/document/nodes/1/id', 'hull', s.active_document, s._record['revision'],
                         operation='mesh')
                self.assertEqual(['hull', 'skin2'], [m['node'] for m in self.batches()[mesh]['members']])
                self.assertEqual(['skin'], [m['node'] for m in self.batches()[peer]['members']])
                fault(self, 'HISTORY_SCOPE_INVALID', s.create_batch, ['skin'], *self.at(s))
                fault(self, 'HISTORY_SCOPE_INVALID', s.create_batch, ['skin'], *self.at(s), operation='absent')
                removed = s.document
                body = removed['workflow'] if version else removed
                operation = body['operations'].pop(0)
                s._edit(removed, None, edge={'kind': 'raw', 'reason': 'document'})
                body['operations'].insert(0, operation)
                s.patch([{'op': 'add', 'path': base + '/operations/0', 'value': operation}],
                        s.active_document, s._record['revision'])
                self.assertEqual({}, s._record['batches']['active'])
                self.assertEqual({mesh, peer}, set(s._record['batches']['ended']))
                s.undo()
                s.undo()
                self.assertEqual({mesh, peer}, set(self.batches()))
                self.assert_accounting()


class Recovery(Base):
    def build(self):
        s = self.session
        created = s.create_batch(['skin', 'skin2'], *self.at(s), ack='one')
        s.edit_typed([{'op': 'addNode', 'node': {'id': 'skin3', 'filter': 'shrink', 'inputs': {'input': 'mesh'}},
                       'batch': created['batch']}], *self.at(s), ack='two')
        s.rename('/nodes/1/id', 'hull', s.active_document, s._record['revision'])
        s.edit_typed([{'op': 'removeNode', 'node': {'id': 'skin2'}}], *self.at(s))
        s.undo()
        s.close()
        return created['batch']

    def refuse(self, change, cause=None):
        payload = self.saved()
        change(self.active(payload))
        self.write(payload)
        caught = fault(self, 'RECOVERY_FAILED', self.open)
        if cause: self.assertEqual(cause, caught.observed.get('cause'), caught.to_dict())

    def test_valid_history_reopens_exactly(self):
        self.build()
        before = self.saved()
        s = self.open()
        self.assertEqual(before['state'], s._state)
        self.assertEqual(before, self.saved())
        self.assert_accounting(s)

    def test_forged_relationships_refuse_with_specific_causes(self):
        self.build()
        original = self.saved()
        snap = lambda r, i: r['undo'][i]
        cases = {
            'parent': (lambda r: snap(r, 2)['vertex'].update(parent=h.mint()), 'HISTORY_PARENT_MISMATCH'),
            'duplicate id': (lambda r: snap(r, 2)['vertex'].update(id=snap(r, 1)['vertex']['id'],
                                                                    group=snap(r, 1)['vertex']['id']),
                             'HISTORY_VERTEX_INVALID'),
            'step position': (lambda r: snap(r, 3)['vertex']['edge']['steps'][0].update(at=0), 'HISTORY_EDGE_REPLAY'),
            'edge kind': (lambda r: snap(r, 3)['vertex'].update(edge={'kind': 'metadata', 'createBatch': h.mint()}),
                          'HISTORY_EDGE_REPLAY'),
            'member projection': (lambda r: next(iter(snap(r, 2)['batches']['active'].values()))['members'][0]
                                  .update(node='mesh'), 'HISTORY_BATCH_INVALID'),
            'registry': (lambda r: next(iter(r['batches']['active'].values()))['members'].append(
                {'member': h.mint(), 'node': 'mesh'}), 'HISTORY_EDGE_REPLAY'),
            'ack': (lambda r: snap(r, 3)['vertex'].update(ack='one'), 'HISTORY_VERTEX_INVALID'),
            'mixed': (lambda r: snap(r, 1).pop('vertex'), None),
            'root': (lambda r: snap(r, 0)['vertex'].update(edge={'kind': 'raw', 'reason': 'other'}),
                     'HISTORY_PARENT_MISMATCH'),
            'scope': (lambda r: next(iter(r['batches']['active'].values()))['scope'].update(operation='mesh'),
                      'HISTORY_EDGE_REPLAY'),
            'group': (lambda r: snap(r, 2)['vertex'].update(group=h.mint()), 'HISTORY_VERTEX_INVALID'),
            'branch rejoin': (lambda r: (snap(r, 2)['vertex'].update(branch=h.mint()),
                                         snap(r, 3)['vertex'].update(branch=snap(r, 1)['vertex']['branch'])),
                              'HISTORY_PARENT_MISMATCH'),
            'oversized edge': (lambda r: snap(r, 3)['vertex']['edge'].update(side=['x' * 20000]), None),
        }
        for name, (change, cause) in cases.items():
            with self.subTest(name):
                self.write(copy.deepcopy(original))
                self.refuse(change, cause)
        self.write(original)
        self.open()

    def test_legacy_migration_is_provisional_until_installed(self):
        self.session.create_batch(['skin'], *self.at(self.session))
        self.session.rename('/nodes/1/id', 'hull', self.session.active_document, self.session._record['revision'])
        self.session.edit_typed([{'op': 'setOption', 'node': {'id': 'hull'}, 'key': 'factor', 'value': 1}],
                                *self.at(self.session))
        self.session.undo()
        self.session.close()
        payload = self.saved()
        record = self.active(payload)
        for item in h.path(record): item.pop('vertex'), item.pop('batches')
        record.pop('retiredVertices', None)
        self.write(payload)
        legacy = self.path().read_bytes()
        s = self.open()
        view = s.status()['history']
        self.assertTrue(view['provisional'])
        self.assertEqual(['root', 'migration', 'migration', 'identity', 'migration'],
                         [item['vertex']['edge']['kind'] for item in h.path(s._record)])
        self.assertEqual(1, len(s._record['redo']))
        first = view['vertex']
        s.close()
        self.assertEqual(legacy, self.path().read_bytes())
        s = self.open()
        self.assertNotEqual(first, s._record['vertex']['id'])  # Never claimed durable before installation.
        s.select('mesh')
        self.assertFalse(s.status()['history']['provisional'])
        installed = s._record['vertex']['id']
        s.redo()
        s.close()
        s = self.open()
        self.assertEqual(installed, s._record['vertex']['parent'])
        with changed_policy():
            s.close()
            payload = self.saved()
            record = self.active(payload)
            for item in h.path(record): item.pop('vertex'), item.pop('batches')
            record.pop('retiredVertices', None)
            self.write(payload)
            legacy = self.path().read_bytes()
            s = self.open()
            self.assertNotIn('identity', [item['vertex']['edge']['kind'] for item in h.path(s._record)])
            self.assertEqual(legacy, self.path().read_bytes())

    def test_oversized_migration_keeps_accepted_behaviour_and_refuses_identity_operations(self):
        s = self.session
        s.set('skin', 'factor', 0.3)
        s.close()
        payload = self.saved()
        record = self.active(payload)
        for item in h.path(record): item.pop('vertex'), item.pop('batches')
        self.write(payload)
        with patch.object(h, 'DOCUMENT_BYTES', 10):
            s = self.open()
            self.assertEqual({'state': 'unavailable', 'reason': 'migrationBudget'}, s.status()['history'])
            fault(self, 'HISTORY_IDENTITY_UNAVAILABLE', s.create_batch, ['skin'], s.active_document,
                  s._record['revision'], None)
            s.undo()
            s.redo()
            s.patch([{'op': 'replace', 'path': '/nodes/1/options/factor', 'value': 0.4}],
                    s.active_document, s._record['revision'])
            self.assertNotIn('vertex', s._record)
            s.close()
        self.assertEqual({'state': 'unavailable', 'reason': 'migrationBudget'},
                         self.active(self.saved())['historyIdentity'])
        s = self.open()
        self.assertEqual(0.4, s.document['nodes'][1]['options']['factor'])


class Barriers(Base):
    provider = 'workflow'
    initial = staticmethod(workflow)

    def build(self, *, undo_last=False):
        s = self.session
        b = s.create_batch(['skin', 'skin2'], *self.at(s), operation='mesh')['batch']
        d = s.create_batch(['skin'], *self.at(s), operation='peer')['batch']
        s.rename('/operations/0/document/nodes/1/id', 'hull', s.active_document, s._record['revision'], operation='mesh')
        inserted = s.edit_typed([{'op': 'addNode', 'node': {'id': 'skin3', 'filter': 'shrink',
                                                            'inputs': {'input': 'mesh'}}, 'batch': b}],
                                *self.at(s), operation='mesh')['minted'][0]['member']
        c = s.create_batch(['hull', 'skin3'], *self.at(s), operation='mesh')['batch']
        if undo_last: s.undo()
        s.close()
        return b, c, d, inserted

    def rename_snapshot(self, record):
        return next(item for item in h.path(record) if item['vertex']['edge']['kind'] == 'identity')

    def test_policy_change_sets_one_persisted_barrier_without_rewriting_intent(self):
        b, c, d, inserted = self.build()
        before = self.saved()
        with changed_policy():
            with patch('schemaxis.console_session.atomic', wraps=atomic) as writes:
                s = self.open()
                self.assertEqual(1, writes.call_count)
            after = self.saved()
            old, new = self.active(before), self.active(after)
            marker = self.rename_snapshot(old)
            moved = self.rename_snapshot(new)
            self.assertEqual(marker['identityTransition'], moved['archivedIdentityTransition'])
            self.assertNotIn('identityTransition', moved)
            self.assertTrue(moved['vertex']['edge']['barrier'])
            for item in (marker, moved):
                item.pop('identityTransition', None), item.pop('archivedIdentityTransition', None)
                item['vertex']['edge'].pop('barrier')
            self.assertEqual(old, new)  # Source, revisions, vertices and registries are unchanged.
            self.assertLessEqual(h.record_bytes(self.active(after)), h.record_bytes(self.active(before)))
            view = self.batches(s)
            self.assertEqual(('unavailable', 'available', 'available'),
                             tuple(view[key]['availability'] for key in (b, c, d)))
            self.assertEqual('authorityChanged', view[b]['reason'])
            fault(self, 'HISTORY_MEMBER_UNAVAILABLE', s.edit_typed,
                  [{'op': 'setOption', 'node': {'member': inserted}, 'key': 'factor', 'value': 1}],
                  *self.at(s), operation='mesh')
            fault(self, 'HISTORY_MEMBER_UNAVAILABLE', s.edit_typed,
                  [{'op': 'addNode', 'node': {'id': 'x', 'filter': 'shrink'}, 'batch': b}], *self.at(s), operation='mesh')
            s.edit_typed([{'op': 'addNode', 'node': {'id': 'x', 'filter': 'shrink', 'inputs': {'input': 'mesh'}},
                           'batch': c}], *self.at(s), operation='mesh')
            fresh = s.create_batch(['hull', 'skin2'], *self.at(s), operation='mesh')
            old_members = {m['member'] for m in view[b]['members']}
            self.assertFalse(old_members & {m['member'] for m in fresh['members']})
            s.close()
            with patch('schemaxis.console_session.atomic', wraps=atomic) as writes:
                s = self.open()
                writes.assert_not_called()
            s.close()
        from schemaxis import identity_transition
        with patch.object(identity_transition, 'verify', wraps=identity_transition.verify) as verified:
            s = self.open()  # The former authority returned.
            self.assertTrue(verified.called)
        self.assertEqual('unavailable', self.batches(s)[b]['availability'])
        self.assertNotIn('identityTransition', self.rename_snapshot(s._record))

    def test_undo_qualifies_from_birth_path_and_redo_crosses_again(self):
        b, c, d, _ = self.build(undo_last=True)
        with changed_policy():
            s = self.open()
            self.assertEqual('unavailable', self.batches(s)[b]['availability'])
            s.redo()
            self.assertEqual('available', self.batches(s)[c]['availability'])
            for _ in range(3): s.undo()
            self.assertEqual(['available', 'available'], [self.batches(s)[k]['availability'] for k in (b, d)])
            s.redo()
            self.assertEqual('unavailable', self.batches(s)[b]['availability'])
            s.undo()
            s.edit_typed([{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 0.3}],
                         *self.at(s), operation='mesh')
            self.assertEqual({b, d}, set(self.batches(s)))
            self.assertEqual('available', self.batches(s)[b]['availability'])
            self.assertNotIn(c, json.dumps(s._record['batches']))

    def test_admission_write_failures_install_exactly_once(self):
        b, *_ = self.build()
        before = self.path().read_bytes()
        with changed_policy():
            with patch('schemaxis.console_session.atomic', side_effect=OSError('before publication')):
                with self.assertRaises(OSError): self.open()
            self.assertEqual(before, self.path().read_bytes())

            def published(path, payload, *args):
                atomic(path, payload, *args)
                raise AtomicPublicationError(path, OSError('directory fsync'))
            with patch('schemaxis.console_session.atomic', side_effect=published):
                with self.assertRaises(AtomicPublicationError): self.open()
            self.assertTrue(self.rename_snapshot(self.active(self.saved()))['vertex']['edge']['barrier'])
        s = self.open()
        self.assertEqual('unavailable', self.batches(s)[b]['availability'])

    def test_barrier_evidence_tamper_and_conservative_forgery(self):
        b, *_ = self.build()
        original = self.saved()

        def archive(item):
            item['archivedIdentityTransition'] = item.pop('identityTransition')
            item['vertex']['edge']['barrier'] = True

        def both(item):
            item['archivedIdentityTransition'] = copy.deepcopy(item['identityTransition'])

        def stale(item):
            archive(item)
            item['archivedIdentityTransition']['proof']['binding']['outputDigest'] = '0' * 64

        def marker(item):
            item['identityTransition']['id'] = h.mint()

        def flip(item):
            archive(item)
            item['vertex']['edge']['barrier'] = False

        for change in (both, stale, marker, flip, lambda item: item['vertex']['edge'].update(barrier=True)):
            payload = copy.deepcopy(original)
            change(self.rename_snapshot(self.active(payload)))
            self.write(payload)
            with self.subTest(getattr(change, '__name__', 'flag only')):
                fault(self, 'RECOVERY_FAILED', self.open)
        payload = copy.deepcopy(original)
        archive(self.rename_snapshot(self.active(payload)))
        self.write(payload)
        s = self.open()  # A forged barrier with valid evidence only removes continuity.
        self.assertEqual('unavailable', self.batches(s)[b]['availability'])
        s.close()
        with changed_policy():
            payload = copy.deepcopy(original)
            self.active(payload)['undo'][-1]['vertex']['edge']['steps'][0]['at'] = 9
            self.write(payload)
            caught = fault(self, 'RECOVERY_FAILED', self.open)
            self.assertEqual('HISTORY_EDGE_REPLAY', caught.observed['cause'])

    def test_native_and_travel_never_read_archived_evidence(self):
        self.build()
        with changed_policy():
            s = self.open()
            with patch.object(s, '_publish_identity') as published:
                for _ in range(3): s.undo()
                for _ in range(3): s.redo()
                published.assert_not_called()
            self.assertNotIn('pendingIdentity', s._runtime)


class MetadataNative(unittest.TestCase):
    """Metadata publications keep the exact native requests and reader ownership of a control."""

    def make(self):
        from schemaxis.console_session import AdaptorConsoleSession
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        s = AdaptorConsoleSession(temp.name, 'paraview')
        self.addCleanup(s.close)
        s._edit(document(), 'mesh')
        graph = Graph()
        client = Recording(graph)
        s.live = client
        graph.apply(document())
        return s, graph, client

    def rename(self, s): s.rename('/nodes/1/id', 'hull', s.active_document, s._record['revision'])

    def batch(self, s): return s.create_batch(['mesh'], *Base.at(s))

    def visible(self):
        def published(path, payload, *args):
            atomic(path, payload, *args)
            raise AtomicPublicationError(path, OSError('directory fsync'))
        return patch('schemaxis.console_session.atomic', side_effect=published)

    def steps(self, s, client, actions):
        """Per-action native request lists, so metadata steps can be compared exactly."""
        result = []
        for action in actions:
            seen = len(client.requests)
            action()
            result.append(client.requests[seen:])
        return result

    def run_sequence(self, aligned, failing):
        s, graph, client = self.make()
        self.rename(s)
        if aligned: s.geometry()
        handle, renamed = graph.active.handles['mesh'], graph.active.handles['hull' if aligned else 'skin']
        revision = s._record['revision']

        def metadata(call):
            def run():
                if failing:
                    with self.visible():
                        with self.assertRaises(AtomicPublicationError): call()
                else:
                    call()
            return run
        actions = [metadata(lambda: self.batch(s)), s.geometry, metadata(s.undo), s.geometry, s.undo, s.geometry,
                   s.redo, s.geometry, metadata(s.redo), s.geometry]
        first = self.steps(s, client, actions[:1])
        self.assertEqual(revision + 1, s._record['revision'])
        if aligned:
            self.assertTrue(s.status()['resident'])
        else:
            self.assertEqual(s._record['revision'], s._runtime['pendingIdentity']['revision'])
            self.assertFalse(s.status()['resident'])
        result = first + self.steps(s, client, actions[1:])
        self.assertEqual(1, graph.native.reads[handle['id']])
        self.assertIs(handle, graph.active.handles['mesh'])
        self.assertIs(renamed, graph.active.handles['hull'])
        self.assertEqual('metadata', s._record['vertex']['edge']['kind'])
        return result

    def control(self, aligned):
        s, graph, client = self.make()
        self.rename(s)
        if aligned: s.geometry()
        return self.steps(s, client, [s.geometry, s.undo, s.geometry, s.redo, s.geometry])

    def test_pending_and_aligned_rename_then_batch_match_control_requests(self):
        for aligned in (False, True):
            control = self.control(aligned)
            for failing in (False, True):
                with self.subTest(aligned=aligned, failing=failing):
                    run = self.run_sequence(aligned, failing)
                    self.assertEqual([[], [], []], [run[0], run[2], run[8]])
                    self.assertEqual([['geometry'], ['geometry']], [run[3], run[9]])
                    self.assertEqual(control, [run[1], run[4], run[5], run[6], run[7]])

    def test_unqualified_or_unpublished_metadata_restores_nothing(self):
        s, graph, client = self.make()
        self.rename(s)
        s._runtime['pendingIdentity']['client'] = 0
        self.batch(s)
        self.assertNotEqual(s._record['revision'], s._runtime['pendingIdentity']['revision'])
        s, graph, client = self.make()
        self.rename(s)
        s.geometry()
        state, runtime = copy.deepcopy(s._state), (s._runtime['resident'], copy.deepcopy(s._runtime['geometry']))
        with patch('schemaxis.console_session.atomic', side_effect=OSError('before publication')):
            with self.assertRaises(OSError): self.batch(s)
        self.assertEqual(state, s._state)
        self.assertEqual(runtime, (s._runtime['resident'], s._runtime['geometry']))
        child = self.batch(s)
        record = s._record
        self.assertNotIn('identityTransition', record)
        self.assertNotIn('archivedIdentityTransition', record)
        self.assertIn('identityTransition', record['undo'][-1])
        self.assertTrue(child['history']['batches'])

    def test_data_domain_reader_and_requests_match_control_after_metadata(self):
        from test_live_identity import Process
        sequences = []
        for with_batch in (False, True):
            s, graph, client = self.make()
            Process.instances = []
            s.live_data.factory = Process
            with patch('schemaxis.adaptors.paraview.mvp.runners.require_paraview', return_value='/test/pvpython'):
                s.execute('data load skin')
                handle = Process.instances[0].worker.active.handles['mesh']
                s.rename('/nodes/0/id', 'globe', s.active_document, s._record['revision'])
                if with_batch: s.create_batch(['skin'], *Base.at(s))
                s.geometry()
                s.execute('data refresh')
                if with_batch: s.undo()
                s.undo()
                s.execute('data refresh')
            sequences.append(list(Process.instances[0].requests))
            self.assertEqual(1, len(Process.instances))
            self.assertEqual(1, Process.instances[0].backend.reads[handle['id']])
        self.assertEqual(sequences[0], sequences[1])


class StrictReplay(Base):
    """Booleans, integers and floats of equal Python value are distinct authored JSON."""

    def forge(self, change):
        """Close, change the saved state with a regenerated checksum, and return the original."""
        self.session.close()
        original = self.saved()
        payload = copy.deepcopy(original)
        change(self.active(payload))
        self.write(payload)
        return original

    def regenerate(self, item):
        item['source'] = json.dumps(item['document'], indent=2, ensure_ascii=False) + '\n'

    def test_unwitnessed_type_changes_refuse_and_unequal_control_refuses(self):
        for before, after in ((False, 0), (0, 0.0), (False, 1), (1, True)):
            with self.subTest(before=before, after=after):
                self.setUp()
                s = self.session
                value = document()
                value['definitions'] = {'nested': {'value': before}}
                s._edit(value, None)
                s.edit_typed([{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 0.7}], *self.at(s))

                def change(record):
                    record['document']['definitions']['nested']['value'] = after
                    self.regenerate(record)
                self.forge(change)
                caught = fault(self, 'RECOVERY_FAILED', self.open)
                self.assertEqual('HISTORY_EDGE_REPLAY', caught.observed['cause'])

    def test_identity_parent_starting_value_and_metadata_content_are_exact(self):
        s = self.session
        value = document()
        value['definitions'] = {'nested': {'value': False}}
        s._edit(value, None)
        s.rename('/nodes/1/id', 'hull', s.active_document, s._record['revision'])

        def parent(record):
            record['undo'][-1]['document']['definitions']['nested']['value'] = 0
            self.regenerate(record['undo'][-1])
        original = self.forge(parent)
        fault(self, 'RECOVERY_FAILED', self.open)
        self.write(original)
        s = self.session = self.open()
        s.create_batch(['skin2'], *self.at(s), starting_value={'filter': 'shrink', 'options': {'factor': 1}})
        s.edit_typed([{'op': 'setOption', 'node': {'id': 'skin2'}, 'key': 'factor', 'value': 0.6}], *self.at(s))
        changes = {
            'starting value': lambda r: next(iter(r['batches']['active'].values()))['startingValue']['options']
            .update(factor=True),
            'metadata content': lambda r: (r['undo'][-1]['document']['definitions']['nested'].update(value=0),
                                           self.regenerate(r['undo'][-1]))}
        for name, change in changes.items():
            with self.subTest(name):
                original = self.forge(change)
                caught = fault(self, 'RECOVERY_FAILED', self.open)
                self.assertEqual('HISTORY_EDGE_REPLAY', caught.observed['cause'])
                self.write(original)
                self.session = self.open()
        self.assertEqual(['skin2'], [m['node'] for batch in self.batches().values() for m in batch['members']])

    def test_yaml_typed_edits_render_exact_types_and_keep_comments(self):
        from schemaxis.core.yaml_documents import dump, load
        s = self.session
        value = document()
        value['nodes'][1]['options']['factor'] = 1.0
        try:
            s.edit_source('# preserve\n' + dump(value), s.active_document, s._record['revision'], 'yaml')
        except SchemaxisError as error:
            if error.fault.code == 'YAML_UNAVAILABLE': self.skipTest('YAML extra unavailable')
            raise
        vertex = s._record['vertex']['id']
        for new in (1, 0.5, 1.0, 0):
            s.edit_typed([{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': new}], *self.at(s))
            parsed = load(s._record['source'])['nodes'][1]['options']['factor']
            self.assertEqual((type(new), new), (type(parsed), parsed))
            self.assertTrue(s._record['source'].startswith('# preserve'))
        s.set('skin2', 'factor', 1)
        self.assertIs(int, type(load(s._record['source'])['nodes'][2]['options']['factor']))
        for _ in range(5): s.undo()
        self.assertEqual(vertex, s._record['vertex']['id'])
        for _ in range(5): s.redo()
        self.reopen()
        self.assertIs(int, type(self.session.document['nodes'][2]['options']['factor']))

    def test_rendered_source_must_parse_to_the_exact_document(self):
        s = self.session
        state, payload = copy.deepcopy(s._state), self.path().read_bytes()
        with patch('schemaxis.authoring.render', return_value=json.dumps(document()) + '\n'):
            fault(self, 'INVALID_SOURCE', s.edit_typed,
                  [{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 0.9}], *self.at(s))
            fault(self, 'INVALID_SOURCE', s.set, 'skin', 'factor', 0.9)
        self.assertEqual((state, payload), (s._state, self.path().read_bytes()))

    def test_legacy_type_divergent_source_stays_available_without_identities(self):
        from schemaxis.core.yaml_documents import dump
        s = self.session
        value = document()
        value['nodes'][1]['options']['factor'] = 1.0
        try:
            dump(value)
        except SchemaxisError as error:
            if error.fault.code == 'YAML_UNAVAILABLE': self.skipTest('YAML extra unavailable')
            raise
        s.close()
        payload = self.saved()
        record = self.active(payload)
        for item in h.path(record): item.pop('vertex'), item.pop('batches')
        record['undo'].append({k: copy.deepcopy(v) for k, v in record.items()
                               if k in ('document', 'name', 'file', 'selected', 'source', 'sourceFormat', 'diagnostics')})
        legacy = copy.deepcopy(value)
        legacy['nodes'][1]['options']['factor'] = 1
        record.update(document=legacy, source='# legacy\n' + dump(value), sourceFormat='yaml', diagnostics=[])
        self.write(payload)
        before = self.path().read_bytes()
        s = self.session = self.open()
        self.assertEqual({'state': 'unavailable', 'reason': 'migrationShape'}, s.status()['history'])
        self.assertEqual(before, self.path().read_bytes())
        fault(self, 'HISTORY_IDENTITY_UNAVAILABLE', s.create_batch, ['skin'], s.active_document, s._record['revision'], None)
        target = Path(self.directory) / 'legacy.yaml'
        s.write_source(s.active_document, s._record['revision'], str(target))
        self.assertTrue(target.read_text().startswith('# legacy'))
        s.undo()
        s.redo()
        self.assertEqual(legacy, s.document)


class ClosedPayloads(Base):
    def test_malformed_caller_payloads_refuse_structurally_without_mutation(self):
        s = self.session
        batch = s.create_batch(['skin'], *self.at(s))['batch']
        node = {'id': 'new', 'filter': 'shrink', 'inputs': {'input': 'mesh'}}
        typed = [[{'op': [], 'node': {'id': 'skin'}}], [{'op': {}, 'node': {'id': 'skin'}}], [{'op': 1, 'node': {}}],
                 [{'op': None, 'node': {'id': 'skin'}}], [None], [[]], {}, 'ops', [],
                 [{'op': 'addNode', 'node': node, 'batch': []}], [{'op': 'addNode', 'node': node, 'batch': {}}],
                 [{'op': 'addNode', 'node': node, 'batch': 1}], [{'op': 'addNode', 'node': [], 'batch': batch}],
                 [{'op': 'addNode', 'node': node, 'index': True}], [{'op': 'removeNode', 'node': {'id': []}}],
                 [{'op': 'removeNode', 'node': {'member': {}}}], [{'op': 'removeNode', 'node': []}],
                 [{'op': 'setOption', 'node': {'id': 'skin'}, 'key': [], 'value': 1}],
                 [{'op': 'setInput', 'node': {'id': 'skin'}, 'port': {}, 'value': 'mesh'}]]
        state, payload = copy.deepcopy(s._state), self.path().read_bytes()
        for ops in typed:
            with self.subTest(ops=ops):
                fault(self, 'HISTORY_OP_INVALID', s.edit_typed, ops, *self.at(s))
        for args, kwargs, code in (([[]], {}, 'HISTORY_BATCH_INVALID'), (['skin'], {}, 'HISTORY_BATCH_INVALID'),
                                   ([[['skin']]], {}, 'HISTORY_BATCH_INVALID'),
                                   ([['skin']], {'starting_value': []}, 'HISTORY_BATCH_INVALID'),
                                   ([['skin']], {'operation': []}, 'HISTORY_SCOPE_INVALID'),
                                   ([['skin']], {'ack': []}, 'HISTORY_ACK_INVALID')):
            with self.subTest(args=args, kwargs=kwargs):
                fault(self, code, s.create_batch, *args, *self.at(s), **kwargs)
        fault(self, 'STALE_HISTORY_VERTEX', s.create_batch, ['skin'], s.active_document, s._record['revision'], [])
        fault(self, 'HISTORY_ACK_INVALID', s.history_ack, s.active_document, {})
        self.assertEqual((state, payload), (s._state, self.path().read_bytes()))

    def test_malformed_recovered_discriminators_refuse_structurally(self):
        s = self.session
        s.edit_typed([{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 0.2}], *self.at(s))
        s.close()
        original = self.saved()
        for change in (lambda r: r['vertex']['edge'].update(kind=[]), lambda r: r['vertex']['edge'].update(kind={}),
                       lambda r: r['vertex']['edge']['steps'][0].update(field=[]),
                       lambda r: r['vertex']['edge']['steps'][0].update(op={}),
                       lambda r: r['batches'].update(ended=[[]]), lambda r: r['vertex'].update(ack=[])):
            payload = copy.deepcopy(original)
            change(self.active(payload))
            self.write(payload)
            fault(self, 'RECOVERY_FAILED', self.open)


class BoundedAdmission(unittest.TestCase):
    def test_measurement_equals_canonical_encoding_at_exact_boundaries(self):
        values = [None, True, False, 0, -1, 10 ** 40, 1.5, -0.0, 1e300, 'a\u0001"\\\u00e9\U0001F600\x7f',
                  {'b': [1, {'c': 'd'}], 'a': True, 'k\n': []}, [[[]]], {}]
        for value in values:
            size = len(encoded(value))
            self.assertEqual(size, h.check_json(value, size))
            if size > 1:
                fault(self, 'HISTORY_METADATA_LIMIT', h.check_json, value, size - 1)

    def test_amplified_values_refuse_before_full_encoding_or_child_materialisation(self):
        import tracemalloc
        cases = ({'filter': 'shrink', 'options': {'values': [10 ** 1000] * 100}},
                 {'filter': 'shrink', 'note': '\u0001' * 16000}, [0] * 200000, 'x' * 10 ** 6)
        for value in cases:
            with self.subTest(kind=type(value).__name__), patch('schemaxis.history_identity.encoded') as encoder:
                tracemalloc.start()
                fault(self, 'HISTORY_METADATA_LIMIT', h.check_json, value, h.STARTING_BYTES)
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                encoder.assert_not_called()
                self.assertLess(peak, 4 * h.STARTING_BYTES)
        fault(self, 'HISTORY_METADATA_INVALID', h.check_json, [10 ** 5000], 10 ** 6)

    def test_default_starting_value_is_admitted_before_copying(self):
        value = document()
        value['nodes'][1]['options']['blob'] = 'x' * (h.STARTING_BYTES + 1)
        with patch.object(h.copy, 'deepcopy', side_effect=AssertionError('copied before admission')):
            fault(self, 'HISTORY_METADATA_LIMIT', h.new_batch, value, None, ['skin'], None, h.empty())

    def test_legacy_migration_projects_exact_bytes_before_minting(self):
        from schemaxis.console_session import AdaptorConsoleSession
        with tempfile.TemporaryDirectory() as directory:
            s = AdaptorConsoleSession(directory, 'paraview')
            s._edit(document(), None)
            for value in (0.1, 0.2, 0.3):
                s.set('skin', 'factor', value)
            s.rename('/nodes/1/id', 'hull', s.active_document, s._record['revision'])
            s.undo()
            record = copy.deepcopy(s._record)
            s.close()
        h.strip(record)
        plan = h.migration_plan(record, h.DOCUMENT_BYTES, record['revision'])
        edges, size = plan
        h.migrate(record, edges)
        self.assertEqual(size, h.record_bytes(record))
        h.strip(record)
        with patch.object(h, 'mint', side_effect=AssertionError('minted before admission')):
            self.assertEqual('migrationBudget', h.migration_plan(record, size - 1, record['revision']))
        long = {'document': {}, 'undo': [{'document': {}} for _ in range(10 ** 5)], 'redo': [], 'revision': 1}
        with patch.object(h, 'mint', side_effect=AssertionError('minted before admission')):
            self.assertEqual('migrationBudget', h.migration_plan(long, 4096, 1))


class RepairRoundTwo(Base):
    provider = 'workflow'
    initial = staticmethod(workflow)

    def legacy(self, name, version=None):
        """A legacy (no-vertex) workspace with a checked rename inside an operation called ``name``."""
        from schemaxis import workflow_design
        self.session.close()
        self.directory = tempfile.mkdtemp(dir=self.directory)
        body = workflow()
        body['operations'][0]['id'] = name
        value = body
        if version == 1:
            value = {'version': 'schemaxis.workflow-design/1', 'workflow': body, 'connections': [], 'controllers': {}}
        elif version == 2:
            value = workflow_design.create(body)
        base = '/workflow' if version else ''
        with patch.object(h, 'EDGE_BYTES', 10 ** 6):
            s = self.session = self.open('workflow-design' if version else 'workflow')
            s._edit(value, None, edge={'kind': 'raw', 'reason': 'document'})
            s.rename(base + '/operations/0/document/nodes/1/id', 'hull', s.active_document, s._record['revision'],
                     operation=name)
            s.close()
        payload = self.saved()
        record = self.active(payload)
        for item in h.path(record): item.pop('vertex'), item.pop('batches')
        record.pop('retiredVertices', None)
        self.write(payload)
        return self.path().read_bytes(), 'workflow-design' if version else 'workflow'

    def test_legacy_long_scope_stays_unavailable_through_commit_and_reopen(self):
        for version in (None, 1, 2):
            for name, available in (('m' * 20009, False), ('mesh', True)):
                with self.subTest(version=version, available=available):
                    before, provider = self.legacy(name, version)
                    record = self.active(json.loads(before))
                    with patch.object(h, 'mint', wraps=h.mint) as minted:
                        s = self.session = self.open(provider)
                    self.assertEqual(before, self.path().read_bytes())
                    view = s.status()['history']
                    if available:
                        self.assertTrue(view['provisional'])
                        self.assertGreater(minted.call_count, 0)
                    else:
                        self.assertEqual({'state': 'unavailable', 'reason': 'migrationBudget'}, view)
                        self.assertEqual(0, minted.call_count)
                        fault(self, 'HISTORY_IDENTITY_UNAVAILABLE', s.create_batch, ['skin'], s.active_document,
                              s._record['revision'], None, operation=name)
                    s.activate(s.active_document)
                    vertex = s._record.get('vertex', {}).get('id')
                    for _ in range(2):
                        s.close()
                        s = self.session = self.open(provider)
                        self.assertEqual(record['source'], s._record['source'])
                        self.assertEqual(vertex, s._record.get('vertex', {}).get('id'))
                    s.undo()
                    self.assertEqual(record['undo'][-1]['source'], s._record['source'])
                    s.redo()
                    target = Path(self.directory) / 'saved.json'
                    s.write_source(s.active_document, s._record['revision'], str(target))
                    self.assertEqual(record['source'], target.read_text())

    def test_planner_admission_is_streamed_and_bounded(self):
        import tracemalloc
        long = {'document': {}, 'undo': [{'document': {}} for _ in range(200000)], 'redo': [], 'revision': 1}
        for limit in (0, 4096):
            with patch.object(h, 'mint', side_effect=AssertionError('minted before admission')):
                tracemalloc.start()
                self.assertEqual('migrationBudget', h.migration_plan(long, limit, 1))
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
            self.assertLess(peak, 64 * 1024, limit)

    def test_starting_filter_negative_integers_and_ack_documents_are_admitted_first(self):
        import tracemalloc
        s = self.session
        state, payload = copy.deepcopy(s._state), self.path().read_bytes()
        deep = []
        for _ in range(2000): deep = [deep]
        sizes = []
        real = h.encoded

        def spy(value):
            data = real(value)
            sizes.append(len(data))
            return data
        with patch('schemaxis.history_identity.encoded', side_effect=spy):
            for value, code in (({'filter': [0] * 200000}, 'HISTORY_METADATA_LIMIT'),
                                ({'filter': deep}, 'HISTORY_METADATA_INVALID'),
                                ({'filter': ['shrink']}, 'HISTORY_BATCH_INVALID'),
                                ({'filter': 'shrink', 'id': 'x'}, 'HISTORY_BATCH_INVALID')):
                with self.subTest(code=code):
                    fault(self, code, s.create_batch, ['skin'], *self.at(s), operation='mesh', starting_value=value)
        self.assertLess(max(sizes, default=0), 1024)
        for value in (2 ** 20000000, -(2 ** 20000000)):
            tracemalloc.start()
            fault(self, 'HISTORY_METADATA_LIMIT', h.check_json, value, h.STARTING_BYTES)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            self.assertLess(peak, 4 * h.STARTING_BYTES)
        for value, size in ((-10 ** 40, 42), (-1, 2), (10 ** 40, 41)):
            self.assertEqual(size, h.check_json(value, size))
            fault(self, 'HISTORY_METADATA_LIMIT', h.check_json, value, size - 1)
        for document in ([], {}, None, 1):
            fault(self, 'UNKNOWN_DOCUMENT', s.history_ack, document, 'ack')
        fault(self, 'UNKNOWN_DOCUMENT', s.history_ack, 'absent', 'ack')
        self.assertEqual((state, payload), (s._state, self.path().read_bytes()))


class CycleFour(Base):
    """Recovery admits every metadata operand first; exact comparison never encodes or copies its operands."""

    def spied(self):
        sizes, real = [], h.encoded

        def spy(value):
            data = real(value)
            sizes.append(len(data))
            return data
        return sizes, patch('schemaxis.history_identity.encoded', side_effect=spy)

    def reopen_refused(self, change):
        self.session.close()
        payload = self.saved()
        change(self.active(payload))
        self.write(payload)
        before = self.path().read_bytes()
        sizes, spy = self.spied()
        with spy:
            caught = fault(self, 'RECOVERY_FAILED', self.open)
        self.assertLess(max(sizes, default=0), 65536)
        self.assertEqual(before, self.path().read_bytes())
        return caught

    def test_vertex_is_admitted_before_identity_evidence_is_consumed(self):
        s = self.session
        s.rename('/nodes/1/id', 'hull', s.active_document, s._record['revision'])
        caught = self.reopen_refused(lambda r: r['vertex']['edge']['scope'].update(operation=[0] * 200000))
        self.assertEqual('HISTORY_METADATA_LIMIT', caught.observed['cause'])

    def test_redundant_document_is_compared_without_encoding(self):
        caught = self.reopen_refused(lambda r: r['document'].update(definitions='x' * 2000000))
        self.assertEqual('RECOVERY_FAILED', caught.code)
        self.write(self.saved())

    def test_exact_comparison_matches_canonical_bytes(self):
        import random
        cases = [(False, 0), (0, 0.0), (0.0, -0.0), (1, True), (None, False), ('é', 'e\u0301'),
                 ({'a': 1, 'b': [1, 2]}, {'b': [1, 2], 'a': 1}), ([1, 2], [2, 1]), ({'a': None}, {}),
                 ('\U0001F600', '\U0001F600'), (1e300, 1e300), (10 ** 30, 10 ** 30), ([[]], [{}])]
        for left, right in cases:
            self.assertEqual(encoded(left) == encoded(right), h.same(left, right), (left, right))
        self.assertFalse(h.same(h.MISSING, None))
        self.assertTrue(h.same(h.MISSING, h.MISSING))
        generator = random.Random(11)

        def value(depth=0):
            pick = generator.random()
            if depth > 4 or pick < 0.45:
                return generator.choice([None, True, False, 0, 1, -1, 0.0, -0.0, 1.0, 2.5, 10 ** 20, 'a', 'é', ''])
            if pick < 0.7:
                return [value(depth + 1) for _ in range(generator.randint(0, 3))]
            return {key: value(depth + 1) for key in generator.sample(['a', 'b', 'c'], generator.randint(0, 3))}
        for _ in range(3000):
            left = value()
            right = copy.deepcopy(left) if generator.random() < 0.5 else value()
            if isinstance(right, dict):
                right = dict(reversed(list(right.items())))
            self.assertEqual(encoded(left) == encoded(right), h.same(left, right))
        deep, other = [], [1]
        for _ in range(5000): deep, other = [deep], [other]
        twin = []
        for _ in range(5000): twin = [twin]
        self.assertTrue(h.same(deep, twin))
        self.assertFalse(h.same(deep, other))
        for bad in (float('nan'), object(), {1: 'a'}):
            fault(self, 'INVALID_DOCUMENT', h.same, bad, bad)

    def test_wide_mismatches_compare_in_constant_memory(self):
        import tracemalloc
        pairs = (([0] * 1000000, [0] * 999999 + [1]), ({'d': 'x' * 2000000}, {'d': 'y'}),
                 ({str(k): k for k in range(200000)}, {str(k): k for k in range(199999)}))
        sizes, spy = self.spied()
        with spy:
            for left, right in pairs:
                tracemalloc.start()
                self.assertFalse(h.same(left, right))
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                self.assertLess(peak, 4096)
        self.assertEqual([], sizes)

    def test_deep_raw_drafts_keep_exact_correspondence_across_history_and_reopen(self):
        from schemaxis.core.yaml_documents import dump
        for fmt in ('json', 'yaml'):
            with self.subTest(format=fmt):
                self.setUp()
                s = self.session
                deep = 'leaf'
                for _ in range(100): deep = {'k': deep}
                value = document()
                value['definitions'] = {'deep': {'$value': deep}}
                try:
                    source = json.dumps(value) if fmt == 'json' else '# deep\n' + dump(value)
                except SchemaxisError as error:
                    if error.fault.code == 'YAML_UNAVAILABLE': self.skipTest('YAML extra unavailable')
                    raise
                s.edit_source(source, s.active_document, s._record['revision'], fmt)
                self.assertTrue(s._record['diagnostics'])
                self.assertEqual(value, s._record['document'])
                s.undo()
                s.redo()
                s = self.reopen()
                self.assertEqual(source, s._record['source'])
                self.assertTrue(h.same(value, s._record['document']))
                s.undo()
                s.edit_typed([{'op': 'setOption', 'node': {'id': 'skin'}, 'key': 'factor', 'value': 0.25}], *self.at(s))
                self.reopen()



class CycleFive(Base):
    """Parsed text with UTF-16 surrogate code points stays a retained draft that Save refuses."""

    PAIR = chr(0xD83D) + chr(0xDE00)

    def yaml(self, value):
        from schemaxis.core.yaml_documents import dump
        try:
            return dump(value)
        except SchemaxisError as error:
            if error.fault.code == 'YAML_UNAVAILABLE': self.skipTest('YAML extra unavailable')
            raise

    def refused_saves(self, pointer):
        """Every Save boundary refuses before writing a file, a baseline, a revision or session bytes."""
        s = self.session
        target = Path(self.directory) / 'existing.yaml'
        target.write_text('kept\n')
        before = (copy.deepcopy(s._state), self.path().read_bytes())
        for call, args, kwargs in (
                (s.write_source, (s.active_document, s._record['revision'], str(Path(self.directory) / 'new.yaml')), {}),
                (s.write_source, (s.active_document, s._record['revision'], str(target)), {'overwrite': True}),
                (s.save, (str(Path(self.directory) / 'new.json'),), {}),
                (s.save, (str(Path(self.directory) / 'new.pvsm'),), {})):
            with patch('schemaxis.console_session.atomic') as publish:
                caught = fault(self, 'UNSUPPORTED_TEXT', call, *args, **kwargs)
                publish.assert_not_called()
            self.assertEqual(pointer, caught.observed['pointer'])
            self.assertIn('The draft is kept', caught.message)
        self.assertEqual(before, (s._state, self.path().read_bytes()))
        self.assertEqual('kept\n', target.read_text())
        self.assertFalse((Path(self.directory) / 'new.yaml').exists())
        self.assertFalse((Path(self.directory) / 'new.json').exists())

    def test_escaped_yaml_pair_is_a_retained_draft_that_save_refuses_until_corrected(self):
        s = self.session
        valid = self.yaml(document())
        source = valid + 'definitions:\n  label: "\\uD83D\\uDE00"\n'
        self.assertTrue(source.isascii())
        draft = s.edit_source(source, s.active_document, s._record['revision'], 'yaml')
        self.assertEqual(['UNSUPPORTED_TEXT'], [item['code'] for item in draft['diagnostics']])
        self.assertEqual(('/definitions/label', source.count('\n')), (draft['diagnostics'][0]['pointer'],
                                                                     draft['diagnostics'][0]['line']))
        self.assertIsNone(s._record['document'])
        self.assertEqual(source, s._record['source'])
        fault(self, 'INVALID_DRAFT', lambda: s.document)
        self.refused_saves('/definitions/label')
        s.undo()
        self.assertEqual(document(), s.document)
        s.redo()
        self.assertEqual(source, s._record['source'])
        s = self.reopen()
        self.assertEqual((source, None, 'UNSUPPORTED_TEXT'),
                         (s._record['source'], s._record['document'], s._record['diagnostics'][0]['code']))
        self.refused_saves('/definitions/label')
        s.undo()
        s.redo()
        corrected = source.replace('\\uD83D\\uDE00', '\\U0001F600')
        s.edit_source(corrected, s.active_document, s._record['revision'], 'yaml')
        self.assertEqual(([], '\U0001F600'), (s._record['diagnostics'], s.document['definitions']['label']))
        target = Path(self.directory) / 'corrected.yaml'
        s.write_source(s.active_document, s._record['revision'], str(target))
        self.assertEqual(corrected.encode('utf-8'), target.read_bytes())
        s.save(str(Path(self.directory) / 'corrected.json'))
        self.assertEqual('\U0001F600', json.loads((Path(self.directory) / 'corrected.json').read_text())
                         ['definitions']['label'])
        s = self.reopen()
        self.assertEqual((corrected, '\U0001F600'), (s._record['source'], s.document['definitions']['label']))
        s.open(str(target))
        self.assertEqual('\U0001F600', s.document['definitions']['label'])
        for _ in range(2): s.undo()
        self.assertEqual(source, s._record['source'])
        s = self.reopen()
        self.assertEqual(source, s._record['source'])

    def test_keys_nested_values_and_lone_surrogates_are_drafts_in_both_formats(self):
        high, low = chr(0xD800), chr(0xDFFF)
        cases = (('yaml', 'definitions:\n  "\\uD83D\\uDE00": 1\n', '/definitions'),
                 ('yaml', 'definitions:\n  deep:\n    - {a: "x\\uDC00"}\n', '/definitions/deep/0/a'),
                 ('yaml', 'definitions:\n  label: "\\uD800"\n', '/definitions/label'),
                 ('yaml', 'definitions:\n  label: "\\uDFFF"\n', '/definitions/label'),
                 ('json', {'label': high}, '/definitions/label'),
                 ('json', {'deep': [{low: 1}]}, '/definitions/deep/0'),
                 ('json', {'pair': self.PAIR[::-1]}, '/definitions/pair'))
        for fmt, fragment, pointer in cases:
            with self.subTest(format=fmt, pointer=pointer):
                self.setUp()
                s = self.session
                if fmt == 'yaml':
                    source = self.yaml(document()) + fragment
                else:
                    source = json.dumps({**document(), 'definitions': fragment}, indent=2) + '\n'
                self.assertTrue(source.isascii())
                s.edit_source(source, s.active_document, s._record['revision'], fmt)
                self.assertEqual([('UNSUPPORTED_TEXT', pointer)],
                                 [(item['code'], item['pointer']) for item in s._record['diagnostics']])
                self.assertIsNone(s._record['document'])
                self.refused_saves(pointer)
                s = self.reopen()
                self.assertEqual(source, s._record['source'])
                s.undo()
                self.assertEqual(document(), s.document)

    def test_ordinary_unicode_and_json_escaped_pairs_save_and_reopen(self):
        text = 'Caf\u00e9 \u8def\u5f84/\u00fcber \U0001F600'
        value = {**document(), 'definitions': {'label': text, 'cl\u00e9 \U0001F600': [text]}}
        sources = (('json', json.dumps(value, indent=2) + '\n'),
                   ('json', json.dumps(value, indent=2, ensure_ascii=False) + '\n'),
                   ('yaml', self.yaml(value)),
                   ('yaml', self.yaml(document()) + 'definitions:\n  label: "Caf\\u00e9 \\u8def\\u5f84/\\u00fcber '
                    '\\U0001F600"\n  "cl\u00e9 \U0001F600":\n    - "' + text + '"\n'))
        self.assertIn('\\ud83d\\ude00', sources[0][1])
        for index, (fmt, source) in enumerate(sources):
            with self.subTest(index=index):
                s = self.session
                s.edit_source(source, s.active_document, s._record['revision'], fmt)
                self.assertEqual(([], value), (s._record['diagnostics'], s.document))
                target = Path(self.directory) / ('saved%d.%s' % (index, fmt))
                s.write_source(s.active_document, s._record['revision'], str(target))
                self.assertEqual(source.encode('utf-8'), target.read_bytes())
                s.save(str(Path(self.directory) / ('exported%d.json' % index)))
                s = self.reopen()
                self.assertEqual((source, value), (s._record['source'], s.document))
                s.open(str(target))
                self.assertEqual(value, s.document)

    def test_structured_and_literal_inputs_cannot_bypass(self):
        s = self.session
        s.create_batch(['skin2'], *self.at(s))
        lone = chr(0xDC00)
        before = (copy.deepcopy(s._state), self.path().read_bytes())
        calls = ((s.patch, ([{'op': 'add', 'path': '/definitions', 'value': {'label': lone}}],
                            s.active_document, s._record['revision'])),
                 (s.patch, ([{'op': 'add', 'path': '/definitions', 'value': {self.PAIR: 1}}],
                            s.active_document, s._record['revision'])),
                 (s.set, ('mesh', 'files', [self.PAIR])),
                 (s.edit_typed, ([{'op': 'setOption', 'node': {'id': 'mesh'}, 'key': 'files',
                                   'value': ['a' + self.PAIR + '.ply']}], *self.at(s))),
                 (s._edit, ({**document(), 'definitions': {'deep': [{'x': lone}]}},)),
                 (s.create_batch, (['skin'], *self.at(s)), {'starting_value': {
                     'filter': 'shrink', 'inputs': {'input': 'mesh'}, 'options': {'factor': lone}}}),
                 (s.edit_source, ('{"a": "' + self.PAIR + '"}', s.active_document, s._record['revision'], 'json')),
                 (s.edit_source, ('a: ' + lone + '\n', s.active_document, s._record['revision'], 'yaml')))
        for call, args, *kwargs in calls:
            with self.subTest(call=call.__name__):
                fault(self, 'UNSUPPORTED_TEXT', call, *args, **(kwargs[0] if kwargs else {}))
                self.assertEqual(before, (s._state, self.path().read_bytes()))
        fault(self, 'INVALID_IDENTITY', s.rename, '/nodes/1/id', lone, s.active_document, s._record['revision'])
        self.assertEqual(before, (s._state, self.path().read_bytes()))
        self.reopen()


if __name__ == '__main__': unittest.main()
