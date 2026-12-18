# Copyright (C) 2026 David L. F. Gaden.
"""Stable authored-history identities, typed ordinary provenance and batch intent.

Pure helpers shared by durable authoring sessions. A history vertex identifies
one exact authored snapshot; Undo and Redo restore the same vertex while the
publication revision keeps increasing. Every snapshot keeps the batch registry
its incoming edge produced. That registry is an intent archive replayed from
bounded evidence: typed steps, a checked identity proof or an explicit batch
creation. It never grants ownership by itself. Availability is derived from the
retained path, so a rename whose policy authority changed becomes a continuity
barrier for the batches of its scope without rewriting stored history.

This is semantic replay validation of retained evidence. It is not
authentication: a consistent rewrite of every trusted origin is out of scope.
"""
import copy
from itertools import chain
from json.encoder import encode_basestring_ascii
import math
import re
import uuid

from .errors import fail
from .core.faults import SchemaxisError
from .storage import encoded

DOCUMENT_BYTES = 16 * 1024 * 1024
WORKSPACE_BYTES = 32 * 1024 * 1024
ENVELOPE_BYTES = 2048
EDGE_BYTES = 16384
REGISTRY_BYTES = 131072
STARTING_BYTES = 32768
OPERATION_BYTES = 2 * 1024 * 1024
BATCHES = 64
MEMBERS = 1024
BATCH_NODES = 64
ENDED = 64
RETIRED = 64
OPERATIONS = 100
ACK = re.compile(r'[A-Za-z0-9._:-]{1,64}')
REASONS = ('source', 'open', 'patch', 'hook', 'document', 'other')
PROTECTED = ('nodes', 'version', 'workflow', 'operations')
FIELDS = {'options': 'key', 'inputs': 'port'}
MISSING = object()


def _json_kind(value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return str
    if isinstance(value, int):
        return int
    if isinstance(value, float):
        if not math.isfinite(value):
            fail('INVALID_DOCUMENT', 'values must be finite JSON data')
        return float
    if isinstance(value, dict):
        return dict
    if isinstance(value, list):
        return list
    fail('INVALID_DOCUMENT', 'values must be finite JSON data')


def _member_pairs(left, right):
    for key in left:
        yield left[key], right[key]


def same(left, right):
    """Exact canonical JSON identity without encoding or copying either operand.

    Equal exactly when ``storage.encoded`` would produce equal bytes: booleans,
    integers and floats never compare equal, floats compare by their canonical
    spelling (so ``-0.0`` differs from ``0.0``), object key order is not
    identity, arrays are ordered and a missing value differs from any value.
    The walk is iterative, stops at the first difference and holds only one
    iterator per nesting level, so valid authored depth needs no metadata limit.
    """
    if left is MISSING or right is MISSING:
        return left is right
    stack = [iter(((left, right),))]
    while stack:
        pair = next(stack[-1], MISSING)
        if pair is MISSING:
            stack.pop()
            continue
        a, b = pair
        kind = _json_kind(a)
        if kind is not _json_kind(b):
            return False
        if kind is dict:
            if len(a) != len(b):
                return False
            for key in a:
                if not isinstance(key, str):
                    fail('INVALID_DOCUMENT', 'JSON object keys must be strings')
                if key not in b:
                    return False
            stack.append(_member_pairs(a, b))
        elif kind is list:
            if len(a) != len(b):
                return False
            stack.append(zip(a, b))
        elif kind is float:
            if float.__repr__(a) != float.__repr__(b):
                return False
        elif kind in (str, int) and a != b:
            return False
    return True


class _Exceeded(Exception):
    """Internal signal: the canonical encoding would exceed the admitted budget."""


def _string_bytes(text, remaining):
    if len(text) + 2 > remaining:
        raise _Exceeded
    size = 2
    for start in range(0, len(text), 4096):
        size += len(encode_basestring_ascii(text[start:start + 4096])) - 2
        if size > remaining:
            raise _Exceeded
    return size


def _scalar_bytes(item, remaining, location):
    if item is None or item is True:
        return 4
    if item is False:
        return 5
    if isinstance(item, str):
        return _string_bytes(item, remaining)
    if isinstance(item, int) and not isinstance(item, bool):
        bits = int.bit_length(item)
        if bits > 64 and (bits - 1) * 0.30102999566 > remaining:
            raise _Exceeded
        try:
            return len(int.__repr__(item))
        except ValueError:
            fail('HISTORY_METADATA_INVALID', 'History metadata integers are too large to encode', location)
    if isinstance(item, float):
        if not math.isfinite(item):
            fail('HISTORY_METADATA_INVALID', 'History metadata numbers must be finite', location)
        return len(float.__repr__(item))
    fail('HISTORY_METADATA_INVALID', 'History metadata must be JSON data', location)


def measure(value, limit, location='$', values=100000):
    """Exact canonical encoded size, or None as soon as it would exceed ``limit``.

    The walk never materialises a container's children ahead of the value
    count, and strings and numbers are measured without a full encoding. The
    result equals ``len(storage.encoded(value))`` for admitted data. Shape,
    depth and value-count violations refuse with structured faults.
    """
    stack, size, count = [[iter((value,)), 0, False, True]], 0, 0
    try:
        while stack:
            frame = stack[-1]
            item = next(frame[0], MISSING)
            if item is MISSING:
                stack.pop()
                continue
            added = 0 if frame[3] else 1
            frame[3] = False
            if frame[2]:
                key, item = item
                if not isinstance(key, str):
                    fail('HISTORY_METADATA_INVALID', 'History metadata object keys must be strings', location)
                added += _string_bytes(key, limit - size - added) + 1
            count += 1
            if count > values:
                fail('HISTORY_METADATA_LIMIT', 'History metadata exceeds its value budget', location, values=values)
            if frame[1] > 64:
                fail('HISTORY_METADATA_INVALID', 'History metadata is limited to 64 nested levels', location)
            if isinstance(item, dict):
                added += 2
                stack.append([iter(item.items()), frame[1] + 1, True, True])
            elif isinstance(item, list):
                added += 2
                stack.append([iter(item), frame[1] + 1, False, True])
            else:
                added += _scalar_bytes(item, limit - size - added, location)
            size += added
            if size > limit:
                raise _Exceeded
    except _Exceeded:
        return None
    return size


def check_json(value, limit, location='$', values=100000):
    """Admit finite JSON metadata within ``limit`` canonical bytes; return its size."""
    size = measure(value, limit, location, values)
    if size is None:
        fail('HISTORY_METADATA_LIMIT', 'History metadata exceeds its byte budget', location, limit=limit)
    return size


def mint():
    return str(uuid.uuid4())


def is_uuid(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def empty():
    return {'active': {}, 'ended': []}


def path(record):
    """Retained storage order: oldest Undo first, current, then Redo in replay order."""
    return list(record['undo']) + [record] + list(reversed(record['redo']))


def retained(record):
    """The same storage order as ``path`` without copying the retained history."""
    return chain(record['undo'], (record,), reversed(record['redo']))


def root(revision):
    identity = mint()
    return {'id': identity, 'parent': None, 'branch': mint(), 'group': identity,
            'revision': revision, 'edge': {'kind': 'root'}}


def child(parent, edge, revision, *, fork, ack=None):
    """A new vertex below ``parent``; publishing over a discarded Redo starts a branch."""
    identity = mint()
    vertex = {'id': identity, 'parent': parent['id'], 'branch': mint() if fork else parent['branch'],
              'group': identity, 'revision': revision, 'edge': edge}
    if ack is not None:
        vertex['ack'] = ack
    return vertex


def proof_marker(snapshot):
    return snapshot.get('identityTransition', snapshot.get('archivedIdentityTransition'))


def snapshot_bytes(snapshot):
    """Accounted history bytes; an identity proof counts once in whichever field holds it."""
    if 'vertex' not in snapshot:
        return 0
    marker = proof_marker(snapshot)
    return (len(encoded(snapshot['vertex'])) + len(encoded(snapshot['batches']))
            + (len(encoded(marker)) if marker is not None else 0))


def record_bytes(record):
    if 'vertex' not in record:
        return 0
    return sum(snapshot_bytes(item) for item in retained(record)) + len(encoded(record.get('retiredVertices', [])))


def retire(retired, discarded):
    """Bounded detail of vertices discarded with Redo. Eviction never proves absence."""
    result = list(retired)
    for item in reversed(discarded):
        vertex = item.get('vertex')
        if vertex:
            entry = {'vertex': vertex['id'], 'revision': vertex['revision']}
            if 'ack' in vertex:
                entry['ack'] = vertex['ack']
            result.append(entry)
    return result[-RETIRED:]


def raw_registry(registry):
    """A raw edge carries no continuity; batch identities move to bounded ended detail."""
    return {'active': {}, 'ended': (list(registry['ended']) + list(registry['active']))[-ENDED:]}


# Schema ------------------------------------------------------------------

def _scope_value(scope, location):
    if (not isinstance(scope, dict) or set(scope) != {'operation'}
            or scope['operation'] is not None and not (isinstance(scope['operation'], str) and scope['operation'])):
        fail('HISTORY_EDGE_INVALID', 'A history scope names one operation or null for the primary document', location)


def check_edge(edge):
    location = '$.vertex.edge'
    if not isinstance(edge, dict):
        fail('HISTORY_EDGE_INVALID', 'History edge must be an object', location)
    kind = edge.get('kind')
    if not isinstance(kind, str):
        fail('HISTORY_EDGE_INVALID', 'History edge kind must be a string', location)
    shapes = {'root': {'kind'}, 'raw': {'kind', 'reason'}, 'migration': {'kind'},
              'typed': {'kind', 'scope', 'steps', 'side'}, 'identity': {'kind', 'marker', 'scope', 'barrier'},
              'metadata': {'kind', 'createBatch'}}
    if kind not in shapes or set(edge) != shapes[kind]:
        fail('HISTORY_EDGE_INVALID', 'Unknown or malformed history edge', location)
    if kind == 'raw' and edge['reason'] not in REASONS:
        fail('HISTORY_EDGE_INVALID', 'Unknown raw edit reason', location)
    if kind == 'metadata' and not is_uuid(edge['createBatch']):
        fail('HISTORY_EDGE_INVALID', 'Batch creation names a core batch identity', location)
    if kind == 'identity':
        _scope_value(edge['scope'], location)
        if not is_uuid(edge['marker']) or type(edge['barrier']) is not bool:
            fail('HISTORY_EDGE_INVALID', 'Identity edge needs its marker and a boolean barrier', location)
    if kind == 'typed':
        _scope_value(edge['scope'], location)
        steps, side = edge['steps'], edge['side']
        if not isinstance(steps, list) or len(steps) > OPERATIONS:
            fail('HISTORY_EDGE_INVALID', 'Typed edge has at most 100 steps', location)
        for step in steps:
            check_step(step)
        if (not isinstance(side, list) or any(not isinstance(key, str) or key in PROTECTED for key in side)
                or len(set(side)) != len(side) or side != sorted(side)
                or side and edge['scope']['operation'] is not None):
            fail('HISTORY_EDGE_INVALID', 'Side keys are sorted, unprotected primary-document fields', location)


def check_step(step):
    location = '$.vertex.edge.steps'
    if not isinstance(step, dict) or type(step.get('at')) is not int or step['at'] < 0:
        fail('HISTORY_EDGE_INVALID', 'Typed step needs a nonnegative position', location)
    op = step.get('op')
    if op in ('set', 'unset'):
        if (set(step) != {'op', 'at', 'field', 'key'} or not isinstance(step['field'], str)
                or step['field'] not in FIELDS or not isinstance(step['key'], str)):
            fail('HISTORY_EDGE_INVALID', 'Typed option/input step is malformed', location)
    elif op == 'insert':
        extra = set(step) - {'op', 'at'}
        if extra not in (set(), {'batch', 'member'}) or extra and not (is_uuid(step['batch']) and is_uuid(step['member'])):
            fail('HISTORY_EDGE_INVALID', 'Typed insert names both batch and member, or neither', location)
    elif op != 'delete' or set(step) != {'op', 'at'}:
        fail('HISTORY_EDGE_INVALID', 'Unknown typed step', location)


def check_vertex(vertex, next_revision):
    location = '$.vertex'
    check_json(vertex, ENVELOPE_BYTES + EDGE_BYTES, location)
    keys = set(vertex) if isinstance(vertex, dict) else set()
    if not {'id', 'parent', 'branch', 'group', 'revision', 'edge'} <= keys or keys - {'id', 'parent', 'branch', 'group', 'revision', 'edge', 'ack'}:
        fail('HISTORY_VERTEX_INVALID', 'History vertex has a closed shape', location)
    if (not all(is_uuid(vertex[key]) for key in ('id', 'branch', 'group'))
            or vertex['parent'] is not None and not is_uuid(vertex['parent']) or vertex['group'] != vertex['id']
            or vertex['revision'] is not None and (type(vertex['revision']) is not int
                                                 or not 0 < vertex['revision'] <= next_revision)
            or 'ack' in vertex and not (isinstance(vertex['ack'], str) and ACK.fullmatch(vertex['ack']))):
        fail('HISTORY_VERTEX_INVALID', 'History vertex identities, revision or acknowledgement are invalid', location)
    check_edge(vertex['edge'])
    if len(encoded(vertex['edge'])) > EDGE_BYTES:
        fail('HISTORY_METADATA_LIMIT', 'History edge exceeds 16 KiB', location)
    if len(encoded({k: v for k, v in vertex.items() if k != 'edge'})) > ENVELOPE_BYTES:
        fail('HISTORY_METADATA_LIMIT', 'History vertex envelope exceeds 2 KiB', location)


def check_starting(value, filter_name):
    if not isinstance(value, dict):
        fail('HISTORY_BATCH_INVALID', 'Starting value is a node without id and with the batch filter', '$.startingValue')
    check_json(value, STARTING_BYTES, '$.startingValue')
    if 'id' in value or not isinstance(value.get('filter'), str) or value['filter'] != filter_name:
        fail('HISTORY_BATCH_INVALID', 'Starting value is a node without id and with the batch filter', '$.startingValue')


def check_registry(registry):
    location = '$.batches'
    check_json(registry, REGISTRY_BYTES, location)
    if not isinstance(registry, dict) or set(registry) != {'active', 'ended'}:
        fail('HISTORY_BATCH_INVALID', 'Batch registry has active and ended entries', location)
    active, ended = registry['active'], registry['ended']
    if (not isinstance(active, dict) or len(active) > BATCHES or not isinstance(ended, list) or len(ended) > ENDED
            or any(not is_uuid(item) for item in list(active) + ended) or len(set(ended)) != len(ended)
            or set(ended) & set(active)):
        fail('HISTORY_BATCH_INVALID', 'Batch registry identities or counts are invalid', location)
    members = set()
    for batch in active.values():
        if not isinstance(batch, dict) or set(batch) != {'scope', 'filter', 'startingValue', 'members'}:
            fail('HISTORY_BATCH_INVALID', 'Batch has a closed shape', location)
        _scope_value(batch['scope'], location)
        if not isinstance(batch['filter'], str) or not isinstance(batch['members'], list) or not batch['members']:
            fail('HISTORY_BATCH_INVALID', 'Batch names a filter and ordered members', location)
        check_starting(batch['startingValue'], batch['filter'])
        for item in batch['members']:
            if (not isinstance(item, dict) or set(item) != {'member', 'node'} or not is_uuid(item['member'])
                    or item['node'] is not None and not isinstance(item['node'], str) or item['member'] in members):
                fail('HISTORY_BATCH_INVALID', 'Batch members are unique core identities with a node or null', location)
            members.add(item['member'])
    if len(members) > MEMBERS:
        fail('HISTORY_METADATA_LIMIT', 'At most 1024 batch members per snapshot', location)


def check_retired(retired):
    check_json(retired, 16384, '$.retiredVertices')
    if not isinstance(retired, list) or len(retired) > RETIRED:
        fail('HISTORY_VERTEX_INVALID', 'Retired history detail is a bounded list', '$.retiredVertices')
    for item in retired:
        if (not isinstance(item, dict) or not {'vertex', 'revision'} <= set(item) or set(item) - {'vertex', 'revision', 'ack'}
                or not is_uuid(item['vertex']) or item['revision'] is not None and type(item['revision']) is not int
                or 'ack' in item and not (isinstance(item['ack'], str) and ACK.fullmatch(item['ack']))):
            fail('HISTORY_VERTEX_INVALID', 'Retired history detail is malformed', '$.retiredVertices')


# Scopes ------------------------------------------------------------------

def primary(document):
    """True for an ordinary graph document whose own nodes form the primary scope."""
    from .identity_rename import DESIGNS, WORKFLOW
    return (isinstance(document, dict) and document.get('version') not in DESIGNS + (WORKFLOW,)
            and isinstance(document.get('nodes'), list) and all(isinstance(n, dict) for n in document['nodes']))


def scope_of(document, operation):
    """The exact base path and scope document; a missing operation never falls back to primary."""
    from .identity_rename import scopes
    if not isinstance(document, dict):
        fail('HISTORY_SCOPE_INVALID', 'History scope needs an authored object')
    workflow, _, members = scopes(document)
    if operation is None:
        if workflow is not None:
            fail('HISTORY_SCOPE_INVALID', 'A workflow is edited through one named operation scope')
        base, scope = (), document
    else:
        match = [item for item in members if item[2] == operation] if workflow is not None else []
        if not isinstance(operation, str) or not match:
            fail('HISTORY_SCOPE_INVALID', 'The named operation scope is absent', operation=operation)
        base, scope = match[0][0], match[0][1]
    if not isinstance(scope.get('nodes'), list) or any(not isinstance(node, dict) for node in scope['nodes']):
        fail('HISTORY_SCOPE_INVALID', 'History scope needs a graph node list', operation=operation)
    return base, scope


def replace_at(document, base, value):
    result = copy.deepcopy(document)
    if not base:
        return copy.deepcopy(value)
    container = result
    for part in base[:-1]:
        container = container[int(part)] if isinstance(container, list) else container[part]
    last = base[-1]
    if isinstance(container, list):
        container[int(last)] = copy.deepcopy(value)
    else:
        container[last] = copy.deepcopy(value)
    return result


def _unique(nodes, name):
    found = [index for index, node in enumerate(nodes) if node.get('id') == name]
    return found[0] if len(found) == 1 else None


# Typed ordinary transactions --------------------------------------------

def _member_node(registry, scope, member, available):
    for batch_id, batch in registry['active'].items():
        for item in batch['members']:
            if item['member'] == member:
                if batch['scope'] != scope:
                    fail('HISTORY_MEMBER_UNKNOWN', 'The member belongs to another scope', member=member)
                if batch_id not in available:
                    fail('HISTORY_MEMBER_UNAVAILABLE', 'This batch lineage crosses a continuity barrier; create a fresh batch',
                         member=member, batch=batch_id)
                if item['node'] is None:
                    fail('HISTORY_MEMBER_ABSENT', 'The member was removed', member=member)
                return item['node']
    fail('HISTORY_MEMBER_UNKNOWN', 'No current batch has this member', member=member)


def apply_ops(document, operation, ops, registry, available, *, allow_empty=False):
    """Apply closed typed operations to the exact base; return child, steps and minted members."""
    if not isinstance(ops, list) or len(ops) > OPERATIONS or not ops and not allow_empty:
        fail('HISTORY_OP_INVALID', 'Provide 1..100 typed operations')
    check_json(ops, OPERATION_BYTES, '$.ops', values=OPERATION_BYTES // 2)
    scope_key = {'operation': operation}
    base, scope = scope_of(document, operation)
    parent_nodes = scope['nodes']
    nodes = copy.deepcopy(parent_nodes)
    tokens = [('parent', index) for index in range(len(nodes))]
    steps, minted = [], []

    def resolve(reference):
        if isinstance(reference, dict) and set(reference) == {'id'} and isinstance(reference['id'], str):
            position = _unique(nodes, reference['id'])
            if position is None:
                fail('HISTORY_OP_INVALID', 'Node reference must name exactly one current node', node=reference['id'])
            return position
        if isinstance(reference, dict) and set(reference) == {'member'} and is_uuid(reference['member']):
            name = _member_node(registry, scope_key, reference['member'], available)
            index = _unique(parent_nodes, name)
            if index is None or ('parent', index) not in tokens:
                fail('HISTORY_MEMBER_ABSENT', 'The member node is no longer present', member=reference['member'])
            return tokens.index(('parent', index))
        fail('HISTORY_OP_INVALID', 'Use {"id": NAME} or {"member": UUID} node references')

    allowed = {'setOption': {'op', 'node', 'key', 'value'}, 'removeOption': {'op', 'node', 'key'},
               'setInput': {'op', 'node', 'port', 'value'}, 'removeInput': {'op', 'node', 'port'},
               'addNode': {'op', 'node', 'index', 'batch'}, 'removeNode': {'op', 'node'}}
    for op in ops:
        kind = op.get('op') if isinstance(op, dict) else None
        if not isinstance(kind, str) or kind not in allowed or set(op) - allowed[kind] or not {'op', 'node'} <= set(op):
            fail('HISTORY_OP_INVALID', 'Unknown typed operation or argument; members are minted by the core',
                 operation=kind if isinstance(kind, str) else None,
                 keys=sorted(set(op) - allowed.get(kind, set())) if isinstance(op, dict) and isinstance(kind, str) else None)
        if kind in ('setOption', 'removeOption', 'setInput', 'removeInput'):
            field = 'options' if 'Option' in kind else 'inputs'
            key = op.get(FIELDS[field])
            if not isinstance(key, str):
                fail('HISTORY_OP_INVALID', 'Option and input names are strings', operation=kind)
            position = resolve(op['node'])
            node = nodes[position]
            values = node.get(field, MISSING)
            if values is not MISSING and not isinstance(values, dict):
                fail('HISTORY_OP_INVALID', 'Node options and inputs must be objects', operation=kind)
            if kind.startswith('set'):
                if 'value' not in op:
                    fail('HISTORY_OP_INVALID', 'Provide a value', operation=kind)
                node.setdefault(field, {})[key] = copy.deepcopy(op['value'])
                steps.append({'op': 'set', 'at': position, 'field': field, 'key': key})
            else:
                if values is MISSING or key not in values:
                    fail('HISTORY_OP_INVALID', 'The option or input is not present', operation=kind, key=key)
                del values[key]
                steps.append({'op': 'unset', 'at': position, 'field': field, 'key': key})
        elif kind == 'removeNode':
            position = resolve(op['node'])
            nodes.pop(position)
            tokens.pop(position)
            steps.append({'op': 'delete', 'at': position})
        else:
            node = op['node']
            if not isinstance(node, dict) or not isinstance(node.get('id'), str) or not isinstance(node.get('filter'), str):
                fail('HISTORY_OP_INVALID', 'A new node needs a string id and filter', operation=kind)
            position = op.get('index', len(nodes))
            if type(position) is not int or not 0 <= position <= len(nodes):
                fail('HISTORY_OP_INVALID', 'Insert position is out of range', operation=kind)
            step = {'op': 'insert', 'at': position}
            if 'batch' in op:
                if not is_uuid(op['batch']):
                    fail('HISTORY_OP_INVALID', 'A batch reference is a core batch identity', operation=kind)
                batch = registry['active'].get(op['batch'])
                if batch is None or batch['scope'] != scope_key:
                    fail('HISTORY_MEMBER_UNKNOWN', 'No current batch of this scope has that identity', batch=op['batch'])
                if op['batch'] not in available:
                    fail('HISTORY_MEMBER_UNAVAILABLE', 'This batch lineage crosses a continuity barrier; create a fresh batch',
                         batch=op['batch'])
                if batch['filter'] != node['filter']:
                    fail('HISTORY_OP_INVALID', 'A batch member keeps the batch filter', batch=op['batch'])
                step.update(batch=op['batch'], member=mint())
                minted.append({'batch': op['batch'], 'member': step['member'], 'node': node['id']})
            nodes.insert(position, copy.deepcopy(node))
            tokens.insert(position, ('new', len(steps)))
            steps.append(step)
    result = replace_at(document, base, {**scope, 'nodes': nodes})
    return result, steps, minted


def typed_effect(parent, child, edge, registry):
    """Replay a typed edge against the exact parent; return the child's batch registry."""
    scope_key = edge['scope']
    operation = scope_key['operation']
    if not isinstance(parent, dict) or not isinstance(child, dict):
        fail('HISTORY_EDGE_REPLAY', 'Typed edges join two authored objects')
    base, parent_scope = scope_of(parent, operation)
    child_base, child_scope = scope_of(child, operation)
    if base != child_base or not same(replace_at(child, base, parent_scope), parent):
        fail('HISTORY_EDGE_REPLAY', 'A typed edge changed authored values outside its scope')
    side = set(edge['side'])
    for key in set(parent_scope) | set(child_scope):
        if key != 'nodes' and key not in side and not same(parent_scope.get(key, MISSING), child_scope.get(key, MISSING)):
            fail('HISTORY_EDGE_REPLAY', 'A typed edge changed an undeclared document field', field=key)
    parent_nodes, child_nodes = parent_scope['nodes'], child_scope['nodes']
    tokens = [('parent', index) for index in range(len(parent_nodes))]
    last, created, inserted = {}, set(), {}
    for number, step in enumerate(edge['steps']):
        at = step['at']
        if step['op'] == 'insert':
            if at > len(tokens):
                fail('HISTORY_EDGE_REPLAY', 'Typed insert position is out of range')
            tokens.insert(at, ('new', number))
            inserted[('new', number)] = step
        else:
            if at >= len(tokens):
                fail('HISTORY_EDGE_REPLAY', 'Typed step position is out of range')
            if step['op'] == 'delete':
                tokens.pop(at)
            else:
                last[(tokens[at], step['field'], step['key'])] = step['op']
                if step['op'] == 'set':
                    created.add((tokens[at], step['field']))
    if len(tokens) != len(child_nodes):
        fail('HISTORY_EDGE_REPLAY', 'Typed steps do not produce the child node count')
    for token, node in zip(tokens, child_nodes):
        if token[0] == 'new':
            if not isinstance(node.get('id'), str) or not isinstance(node.get('filter'), str):
                fail('HISTORY_EDGE_REPLAY', 'Inserted node needs an id and filter')
            continue
        before = parent_nodes[token[1]]
        if not same({k: v for k, v in before.items() if k not in FIELDS}, {k: v for k, v in node.items() if k not in FIELDS}):
            fail('HISTORY_EDGE_REPLAY', 'A surviving node changed outside its witnessed options and inputs')
        for field in FIELDS:
            mentioned = {key: op for (item, name, key), op in last.items() if item == token and name == field}
            old, new = before.get(field, MISSING), node.get(field, MISSING)
            if not mentioned:
                if not same(old, new):
                    fail('HISTORY_EDGE_REPLAY', 'An unwitnessed option or input changed', field=field)
                continue
            if old is not MISSING and not isinstance(old, dict) or new is MISSING and old is not MISSING:
                fail('HISTORY_EDGE_REPLAY', 'Witnessed options and inputs remain objects', field=field)
            if new is MISSING:
                if (token, field) in created:
                    fail('HISTORY_EDGE_REPLAY', 'A set option or input is missing', field=field)
                continue
            if not isinstance(new, dict) or old is MISSING and (token, field) not in created:
                fail('HISTORY_EDGE_REPLAY', 'Options and inputs appear only through a witnessed set', field=field)
            old = {} if old is MISSING else old
            for key in set(old) | set(new):
                op = mentioned.get(key)
                if op == 'set' and key not in new or op == 'unset' and key in new:
                    fail('HISTORY_EDGE_REPLAY', 'Witnessed option or input result differs', field=field, key=key)
                if op is None and not same(old.get(key, MISSING), new.get(key, MISSING)):
                    fail('HISTORY_EDGE_REPLAY', 'An unwitnessed option or input changed', field=field, key=key)
    result = copy.deepcopy(registry)
    names = {}
    for index, node in enumerate(parent_nodes):
        names.setdefault(node.get('id'), []).append(index)
    surviving = {token[1] for token in tokens if token[0] == 'parent'}
    for batch in result['active'].values():
        if batch['scope'] != scope_key:
            continue
        for item in batch['members']:
            if item['node'] is not None:
                found = names.get(item['node'], [])
                if len(found) != 1:
                    fail('HISTORY_MEMBER_PROJECTION', 'A batch member does not name one parent node')
                if found[0] not in surviving:
                    item['node'] = None
    for number, step in enumerate(edge['steps']):
        if 'batch' not in step:
            continue
        batch = result['active'].get(step['batch'])
        if batch is None or batch['scope'] != scope_key:
            fail('HISTORY_EDGE_REPLAY', 'Typed insert names a batch absent from its scope')
        token = ('new', number)
        node = child_nodes[tokens.index(token)] if token in tokens else None
        if node is not None and node.get('filter') != batch['filter']:
            fail('HISTORY_EDGE_REPLAY', 'Inserted member does not keep the batch filter')
        batch['members'].append({'member': step['member'], 'node': None if node is None else node['id']})
    return result


def side_keys(expected, actual):
    """Top-level fields an adaptor hook changed relative to the closed typed result."""
    if not isinstance(expected, dict) or not isinstance(actual, dict):
        return None
    changed = sorted(key for key in set(expected) | set(actual) if not same(expected.get(key, MISSING), actual.get(key, MISSING)))
    return None if any(key in PROTECTED for key in changed) else changed


# Batches and identity ----------------------------------------------------

def new_batch(document, operation, names, starting_value, registry):
    """Create one batch from existing scope nodes with core-minted batch/member identities."""
    _, scope = scope_of(document, operation)
    nodes = scope['nodes']
    if (not isinstance(names, list) or not 1 <= len(names) <= BATCH_NODES
            or any(not isinstance(name, str) for name in names) or len(set(names)) != len(names)):
        fail('HISTORY_BATCH_INVALID', 'Name 1..64 distinct existing nodes')
    selected = []
    for name in names:
        position = _unique(nodes, name)
        if position is None:
            fail('HISTORY_BATCH_INVALID', 'Batch members must name exactly one existing node', node=name)
        selected.append(nodes[position])
    filters = {node.get('filter') for node in selected}
    if len(filters) != 1 or not isinstance(selected[0].get('filter'), str):
        fail('HISTORY_BATCH_INVALID', 'Batch members share one filter')
    filter_name = selected[0]['filter']
    if starting_value is None:
        starting_value = {key: value for key, value in selected[0].items() if key != 'id'}
    check_starting(starting_value, filter_name)
    starting_value = copy.deepcopy(starting_value)
    identity = mint()
    result = copy.deepcopy(registry)
    result['active'][identity] = {'scope': {'operation': operation}, 'filter': filter_name,
                                  'startingValue': starting_value,
                                  'members': [{'member': mint(), 'node': name} for name in names]}
    check_registry(result)
    return identity, result


def rename_registry(registry, operation, old, new):
    result = copy.deepcopy(registry)
    for batch in result['active'].values():
        if batch['scope'] == {'operation': operation}:
            for item in batch['members']:
                if item['node'] == old:
                    item['node'] = new
    return result


def preadmit(record, next_revision):
    """Admit every retained vertex, registry and retired entry before anything consumes their fields."""
    for item in retained(record):
        check_vertex(item.get('vertex'), next_revision)
        check_registry(item.get('batches'))
    check_retired(record.get('retiredVertices', []))


def admit(snapshot):
    """Check one snapshot's identity evidence; return True if a barrier is newly set.

    A changed or removed authority moves the original proof into a history-only
    field and sets the edge barrier. The authored document, revision and vertex
    identities stay unchanged. Unchanged authority still requires full proof.
    """
    from .identity_transition import stored, verify, current_policy_digest
    vertex = snapshot.get('vertex')
    edge = vertex.get('edge') if isinstance(vertex, dict) else None
    if not isinstance(edge, dict):
        fail('HISTORY_EDGE_INVALID', 'History vertex needs an edge')
    present = [key for key in ('identityTransition', 'archivedIdentityTransition') if key in snapshot]
    if edge.get('kind') != 'identity':
        if present:
            fail('HISTORY_BARRIER_INVALID', 'Only identity edges carry identity evidence')
        return False
    barrier = edge.get('barrier')
    if type(barrier) is not bool:
        fail('HISTORY_BARRIER_INVALID', 'Identity edge barrier must be boolean')
    key = 'archivedIdentityTransition' if barrier else 'identityTransition'
    marker = snapshot.get(key)
    if (present != [key] or not isinstance(marker, dict) or set(marker) != {'id', 'proof'}
            or marker['id'] != edge.get('marker') or not is_uuid(marker['id'])):
        fail('HISTORY_BARRIER_INVALID', 'Identity edge evidence is missing, duplicated or misplaced')
    if not same(stored(marker['proof']), snapshot['document']):
        fail('HISTORY_BARRIER_INVALID', 'Identity evidence differs from its snapshot')
    if not same(edge.get('scope', MISSING), {'operation': marker['proof']['binding']['operation']}):
        fail('HISTORY_BARRIER_INVALID', 'Identity edge scope differs from its evidence')
    if current_policy_digest(marker['proof']) == marker['proof']['binding']['policyDigest']:
        verify(marker['proof'])
        return False
    if barrier:
        return False
    snapshot['archivedIdentityTransition'] = snapshot.pop('identityTransition')
    edge['barrier'] = True
    return True


# Validation and derived availability ------------------------------------

def _projection(snapshot):
    for batch in snapshot['batches']['active'].values():
        _, scope = scope_of(snapshot['document'], batch['scope']['operation'])
        bound = set()
        for item in batch['members']:
            if item['node'] is None:
                continue
            position = _unique(scope['nodes'], item['node'])
            if position is None or scope['nodes'][position].get('filter') != batch['filter'] or item['node'] in bound:
                fail('HISTORY_MEMBER_PROJECTION', 'Batch member does not project to one node with the batch filter')
            bound.add(item['node'])


def _effect(parent, current):
    edge = current['vertex']['edge']
    kind = edge['kind']
    if kind == 'raw':
        return raw_registry(parent['batches'])
    if kind == 'migration':
        if not same(parent['batches'], empty()):
            fail('HISTORY_EDGE_REPLAY', 'Migration edges carry no batch continuity')
        return empty()
    if kind == 'typed':
        for item in (parent, current):
            if item.get('diagnostics') or not isinstance(item.get('document'), dict):
                fail('HISTORY_EDGE_REPLAY', 'Typed edges join valid authored drafts')
        return typed_effect(parent['document'], current['document'], edge, parent['batches'])
    if kind == 'identity':
        marker = proof_marker(current)
        if not same(marker['proof']['before'], parent['document']):
            fail('HISTORY_EDGE_REPLAY', 'Identity evidence does not start at its parent snapshot')
        bound = marker['proof']['binding']
        return rename_registry(parent['batches'], bound['operation'], bound['old'], bound['new'])
    if kind == 'metadata':
        for key in ('document', 'source', 'sourceFormat', 'diagnostics'):
            if not same(parent.get(key, MISSING), current.get(key, MISSING)):
                fail('HISTORY_EDGE_REPLAY', 'Metadata edges keep the exact authored source')
        identity = edge['createBatch']
        batch = current['batches']['active'].get(identity)
        if identity in parent['batches']['active'] or batch is None:
            fail('HISTORY_EDGE_REPLAY', 'Batch creation adds exactly its named batch')
        result = copy.deepcopy(parent['batches'])
        result['active'][identity] = copy.deepcopy(batch)
        names = [item['node'] for item in batch['members']]
        check = new_batch(current['document'], batch['scope']['operation'], names, batch['startingValue'], empty())
        if check[1]['active'][check[0]]['filter'] != batch['filter']:
            fail('HISTORY_EDGE_REPLAY', 'Batch creation filter differs from its members')
        return result
    fail('HISTORY_EDGE_REPLAY', 'Only the first retained snapshot is a root')


def validate(record, next_revision):
    """Replay all retained history metadata of one record; refuse any inconsistency."""
    items = path(record)
    ids, branches, batches, members, acks = set(), set(), set(), set(), set()
    for index, item in enumerate(items):
        vertex = item.get('vertex')
        check_vertex(vertex, next_revision)
        check_registry(item.get('batches'))
        registry = item['batches']
        if vertex['id'] in ids:
            fail('HISTORY_VERTEX_INVALID', 'History vertex identities are unique')
        if index == 0:
            if vertex['parent'] is not None or not same(vertex['edge'], {'kind': 'root'}) or not same(registry, empty()):
                fail('HISTORY_PARENT_MISMATCH', 'The first retained snapshot is the trusted empty root')
        else:
            parent = items[index - 1]
            if vertex['parent'] != parent['vertex']['id']:
                fail('HISTORY_PARENT_MISMATCH', 'History vertex parent differs from the retained path')
            if vertex['branch'] != parent['vertex']['branch'] and vertex['branch'] in branches:
                fail('HISTORY_PARENT_MISMATCH', 'A new branch identity cannot rejoin an earlier branch')
            if isinstance(vertex['revision'], int) and isinstance(parent['vertex']['revision'], int) \
                    and vertex['revision'] <= parent['vertex']['revision']:
                fail('HISTORY_PARENT_MISMATCH', 'Publication revisions increase along the history path')
            if not same(registry, _effect(parent, item)):
                fail('HISTORY_EDGE_REPLAY', 'Stored batch registry differs from its replayed edge')
            born = set(registry['active']) - set(parent['batches']['active'])
            new_members = {m['member'] for b in registry['active'].values() for m in b['members']} - {
                m['member'] for b in parent['batches']['active'].values() for m in b['members']}
            if born & batches or new_members & members:
                fail('HISTORY_EDGE_REPLAY', 'Batch and member identities are never reused')
        _projection(item)
        if 'ack' in vertex:
            if vertex['ack'] in acks:
                fail('HISTORY_VERTEX_INVALID', 'Acknowledgement tokens are unique in retained history')
            acks.add(vertex['ack'])
        ids.add(vertex['id'])
        branches.add(vertex['branch'])
        batches |= set(registry['active']) | set(registry['ended'])
        members |= {m['member'] for b in registry['active'].values() for m in b['members']}
    retired = record.get('retiredVertices', [])
    check_retired(retired)
    if 'retiredVertices' in record and not retired or {item['vertex'] for item in retired} & ids:
        fail('HISTORY_VERTEX_INVALID', 'Retired detail names only discarded vertices')


def availability(record):
    """Current batches mapped to None when available, else the barrier vertex they cross."""
    items = path(record)
    current = len(record['undo'])
    births, barriers = {}, []
    for index in range(current + 1):
        edge = items[index]['vertex']['edge']
        if edge['kind'] == 'metadata':
            births[edge['createBatch']] = index
        elif edge['kind'] == 'identity' and edge['barrier']:
            barriers.append((index, edge['scope'], items[index]['vertex']['id']))
    result = {}
    for identity, batch in items[current]['batches']['active'].items():
        start = births.get(identity, -1)
        crossed = [vertex for index, scope, vertex in barriers if index > start and scope == batch['scope']]
        result[identity] = crossed[0] if crossed else None
    return result


_TEMPLATE = '00000000-0000-0000-0000-000000000000'


def _planned_vertex(vertex, next_revision):
    """Canonical bytes of a planned vertex admitted by recovery's own checks, else a fallback reason."""
    if measure(vertex['edge'], EDGE_BYTES, '$.vertex.edge') is None:
        return 'migrationBudget'
    try:
        check_vertex(vertex, next_revision)
    except SchemaxisError as error:
        if error.fault.code == 'HISTORY_METADATA_LIMIT':
            return 'migrationBudget'
        if error.fault.code in ('HISTORY_METADATA_INVALID', 'HISTORY_VERTEX_INVALID', 'HISTORY_EDGE_INVALID'):
            return 'migrationShape'
        raise
    return len(encoded(vertex))


def migration_plan(record, limit, next_revision):
    """Plan provisional edges for a legacy record without minting or copying its history.

    Each projected vertex must pass the same shape and per-item limits recovery
    applies, and the running total the remaining ``limit``. Returns
    ``(edges, bytes)``, ``'migrationShape'`` when retained evidence or a projected
    vertex does not fit the closed shape, or ``'migrationBudget'`` as soon as a
    limit is exceeded. Only admitted edges are retained while planning.
    """
    edges, size, registry, previous = [], 0, len(encoded(empty())), None
    for index, item in enumerate(retained(record)):
        marker = item.get('identityTransition')
        if marker is None:
            edge = {'kind': 'root'} if index == 0 else {'kind': 'migration'}
        elif (previous is None or not same(marker['proof']['before'], previous['document'])
                or not same(marker['proof']['after'], item['document'])):
            return 'migrationShape'
        else:
            edge = {'kind': 'identity', 'marker': marker['id'],
                    'scope': {'operation': marker['proof']['binding']['operation']}, 'barrier': False}
        vertex = {'id': _TEMPLATE, 'parent': None if index == 0 else _TEMPLATE, 'branch': _TEMPLATE,
                  'group': _TEMPLATE, 'revision': record['revision'] if item is record else None, 'edge': edge}
        planned = _planned_vertex(vertex, next_revision)
        if isinstance(planned, str):
            return planned
        size += planned + registry
        if size > limit:
            return 'migrationBudget'
        if marker is not None:
            proof = measure(marker, limit - size, '$.identityTransition', values=limit)
            if proof is None:
                return 'migrationBudget'
            size += proof
        edges.append(edge)
        previous = item
    size += len(encoded(record.get('retiredVertices', [])))
    return 'migrationBudget' if size > limit else (edges, size)


def migrate(record, edges):
    """Mint provisional identities for a legacy record from its admitted plan."""
    branch, parent = mint(), None
    for item, edge in zip(retained(record), edges):
        identity = mint()
        item['vertex'] = {'id': identity, 'parent': parent, 'branch': branch, 'group': identity,
                          'revision': record['revision'] if item is record else None, 'edge': edge}
        item['batches'] = empty()
        parent = identity


def strip(record):
    for item in retained(record):
        item.pop('vertex', None)
        item.pop('batches', None)


def holder(record, ack):
    """Where an acknowledgement token is retained, if anywhere; eviction proves nothing."""
    undo = len(record['undo'])
    for index, item in enumerate(path(record)):
        vertex = item.get('vertex', {})
        if vertex.get('ack') == ack:
            position = 'undo' if index < undo else 'current' if index == undo else 'redo'
            return {'state': 'retained', 'vertex': vertex['id'], 'publishedRevision': vertex['revision'],
                    'position': position}
    for item in record.get('retiredVertices', []):
        if item.get('ack') == ack:
            return {'state': 'retired', 'vertex': item['vertex'], 'publishedRevision': item['revision']}
    return None


def locate(record, vertex_id):
    undo = len(record['undo'])
    for index, item in enumerate(path(record)):
        if item.get('vertex', {}).get('id') == vertex_id:
            return 'undo' if index < undo else 'current' if index == undo else 'redo'
    if any(item['vertex'] == vertex_id for item in record.get('retiredVertices', [])):
        return 'retired'
    return 'unknown'
