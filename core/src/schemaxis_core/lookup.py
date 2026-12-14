# Copyright (C) 2026 David L. F. Gaden.
"""Layer 1, the lookup: every place in a workflow is read here, and gives back data.

A place is read by pointer (`$document`) or by name (inside `$expr`). What comes
back is the value itself with its type. A value that depends on a sweep or on
an output that does not exist yet comes back as a Late: its type and what it
waits for are known now, its value when a state is chosen and the job that
produces it has finished. Checking, planning and running all read through here.
"""
from collections.abc import Hashable, Iterable
import re

from . import composition, expr
from .expr.values import JSON, STRING, UNKNOWN
from .faults import Fault
from .naming import key
from .sweeps import Sweeps

SECTIONS = ('dimensions', 'settings', 'definitions')
IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')


class Late:
    """A value known only at a state, or only once another stage's output exists."""

    __slots__ = ('type', 'needs', 'read', 'output')

    def __init__(self, type, needs, read, output=None):
        self.type = type            # its type in the expression language
        self.needs = frozenset(needs)   # ('sweep', identity) and ('output', stage, name)
        self.read = read            # read(context) gives the value
        self.output = output        # the declaration of the output it hands over, if it is one

    @property
    def sweeps(self):
        return {need[1] for need in self.needs if need[0] == 'sweep'}

    @property
    def stages(self):
        return {need[1] for need in self.needs if need[0] == 'output'}


class Context:
    """One state as a job sees it: where each sweep stands and what earlier jobs produced."""

    def __init__(self, position, output=None):
        self.position = position
        self.output = output


def lates(tree):
    """Every Late inside resolved data."""
    if isinstance(tree, Late):
        yield tree
    elif isinstance(tree, dict):
        for value in tree.values():
            yield from lates(value)
    elif isinstance(tree, list):
        for value in tree:
            yield from lates(value)


def realise(tree, context):
    """Resolved data with every Late replaced by its value in this context."""
    if isinstance(tree, Late):
        return tree.read(context)
    if isinstance(tree, dict):
        return {key: realise(value, context) for key, value in tree.items()}
    if isinstance(tree, list):
        return [realise(value, context) for value in tree]
    return tree


def kind(tree):
    """Type of resolved data in the expression language."""
    if isinstance(tree, Late):
        return tree.type
    return JSON if any(True for _ in lates(tree)) else expr.classify(tree)


def escape(token):
    return str(token).replace('~', '~0').replace('/', '~1')


def tokens(pointer, location):
    if pointer and not pointer.startswith('/') or re.search(r'~(?![01])', pointer):
        raise Fault('INVALID_DOCUMENT_REFERENCE', f'{pointer!r} is not a pointer', location)
    return [part.replace('~1', '/').replace('~0', '~') for part in pointer.split('/')[1:]]


def absolute(reference, site):
    """The pointer a `$document` reference written at `site` stands for."""
    if not isinstance(reference, str) or not reference.startswith(('/', './', '../')):
        raise Fault('INVALID_DOCUMENT_REFERENCE', 'use a pointer starting with /, ./ or ../', site)
    if reference.startswith('/'):
        return reference
    parts = site.split('/')[1:-1]
    for token in reference.split('/'):
        if token == '..':
            if not parts:
                raise Fault('INVALID_DOCUMENT_REFERENCE', 'the reference leaves the workflow', site)
            parts.pop()
        elif token != '.':
            parts.append(token)
    return ''.join('/' + part for part in parts)


def pick(value, path, location):
    for key in path:
        present = (isinstance(value, dict) and key in value) or (
            isinstance(value, list) and type(key) is int and 0 <= key < len(value))
        if not present:
            raise Fault('UNKNOWN_SWEEP_MEMBER', f'the sweep value has no {key!r}', location)
        value = value[key]
    return value


class _Entry(expr.Binding):
    """How an expression sees a place: constant data, or something read at a state."""

    def __init__(self, tree, label):
        needs = frozenset().union(*[late.needs for late in lates(tree)])
        if not needs:
            super().__init__(expr.classify(tree), known=tree, label=label)
        else:
            phase = expr.OBSERVED if any(need[0] == 'output' for need in needs) else expr.VISIT
            super().__init__(kind(tree), phase, needs, label=label)
        self.tree = tree

    def read(self, context):
        return realise(self.tree, context)


class _Space(expr.Namespace):
    """A reserved root of the expression language: a container, not a value."""

    def __init__(self, label, names, member):
        super().__init__(label)
        self.names, self.find = names, member

    def member(self, name):
        return self.find(name) if name in self.names() else None

    def available(self):
        return sorted(self.names())


class _Names(expr.Environment):
    """Names as seen from one stage's document, or from the workflow itself."""

    def __init__(self, lookup, stage):
        self.lookup, self.stage = lookup, stage

    def section(self, base, name):
        entries = self.lookup.raw(base + '/' + name, default={})
        return _Space(name, lambda: entries, lambda key: self.lookup.entry(f'{base}/{name}/{escape(key)}'))

    def sweeps(self, base):
        declared = self.lookup.declared.get(base, {})
        return _Space('sweeps', lambda: declared, lambda key: _Entry(self.lookup.swept(*declared[key]), key))

    def root(self, base):
        spaces = {name: self.section(base, name) for name in SECTIONS}
        spaces['sweeps'] = self.sweeps(base)
        return spaces

    def stages(self):
        lookup, limit = self.lookup, self.stage

        def outputs(identity):
            index = lookup.index_of(identity, limit, lookup.pointer_of(limit))
            declared = lookup.outputs(index)
            return _Space(identity, lambda: declared, lambda name: _Entry(lookup.produced(index, name), name))
        return _Space('stages', lambda: [stage['id'] for stage in lookup.document['stages']], outputs)

    def resolve(self, name, quoted):
        own = self.lookup.pointer_of(self.stage)
        if not quoted:
            if name in SECTIONS or name == 'sweeps':
                return self.root(own)[name]
            if name == 'workflow':
                spaces = self.root('')
                return _Space('workflow', lambda: spaces, spaces.get)
            if name == 'stages':
                return self.stages()
        for base in dict.fromkeys((own, '')):
            found = [space.member(name) for space in self.root(base).values()]
            found = [entry for entry in found if entry is not None]
            if len(found) > 1:
                raise expr.ExprFault('EXPR_AMBIGUOUS_NAME', f'`{name}` is in more than one section; write '
                                     f'the section first, as in settings.{name}', name=name)
            if found:
                return found[0]
        return None

    def available(self):
        return sorted({name for base in (self.lookup.pointer_of(self.stage), '')
                       for space in self.root(base).values() for name in space.names()})


class Lookup:
    """One bound workflow, read by pointer or by name."""

    def __init__(self, document, adaptors, told=None):
        self.document = document
        self.adaptors = adaptors
        self.told = told or {}      # (stage, place) -> the values of a sweep whose length arrived late
        self.late = {}              # stage -> the places in its document whose values are not known yet
        self.sweeps = Sweeps(document.get('maxStates', 10000))
        self.cache, self.active, self.declared, self.described = {}, [], {}, {}
        self.named = {}     # sweep -> what it is called where it is written, with its values
        for base in [''] + [self.pointer_of(index) for index in range(len(document['stages']))]:
            self.declare(base)

    # Places

    def pointer_of(self, stage):
        return '' if stage is None else f'/stages/{stage}/document'

    def stage_at(self, pointer):
        found = re.match(r'/stages/(\d+)/document(/|$)', pointer)
        return int(found.group(1)) if found else None

    def raw(self, pointer, location=None, default=None):
        value = self.document
        for token in tokens(pointer, location or pointer):
            if isinstance(value, dict) and token in value:
                value = value[token]
            elif isinstance(value, list) and re.fullmatch(r'0|[1-9][0-9]*', token) and int(token) < len(value):
                value = value[int(token)]
            elif default is not None:
                return default
            else:
                raise Fault('UNKNOWN_DOCUMENT_REFERENCE', f'there is nothing at {pointer!r}', location or pointer)
        return value

    def at(self, pointer, location=None):
        """The data at a place: constants, with a Late wherever a value is not known yet."""
        if pointer in self.cache:
            return self.cache[pointer]
        if pointer in self.active:
            raise Fault('DOCUMENT_CYCLE', 'this place is defined in terms of itself', location or pointer,
                        chain=self.active[self.active.index(pointer):] + [pointer])
        value = self.raw(pointer, location)
        self.active.append(pointer)
        try:
            result = self.resolve(value, pointer)
        finally:
            self.active.pop()
        self.cache[pointer] = result
        return result

    def entry(self, pointer):
        return _Entry(self.at(pointer), pointer)

    # Sweeps written in a `sweeps` list

    def declare(self, base):
        entries = self.raw(base + '/sweeps', default=[])
        location = base + '/sweeps'
        if not isinstance(entries, list):
            raise Fault('INVALID_SWEEP', 'sweeps is a list', location)
        owner = '' if not base else self.document['stages'][self.stage_at(base)]['id'] + '/'
        table = self.declared[base] = {}
        for index, entry in enumerate(entries):
            place = f'{location}/{index}'
            if (not isinstance(entry, dict) or set(entry) != {'name', 'values'} or not isinstance(entry['name'], str)
                    or not isinstance(entry['values'], list) or not entry['values'] or entry['name'] in table):
                raise Fault('INVALID_SWEEP', 'a sweep has a name of its own and a list of values', place)
            identity = self.sweeps.add(owner + entry['name'], len(entry['values']), place)
            table[entry['name']] = (identity, entry['values'])
            self.named[identity] = {entry['name']: entry['values']}

    def swept(self, identity, values, path=(), location=''):
        chosen = [pick(value, path, location) for value in values]
        kinds = {expr.classify(value) for value in chosen}
        return Late(kinds.pop() if len(kinds) == 1 else UNKNOWN, [('sweep', identity)],
                    lambda context: chosen[context.position[identity]])

    # Stages and their outputs

    def index_of(self, identity, before, location):
        ids = [stage['id'] for stage in self.document['stages']]
        if identity not in ids:
            raise Fault('UNKNOWN_STAGE', f'there is no stage {identity!r}', location, available=ids)
        index = ids.index(identity)
        if before is not None and index >= before:
            raise Fault('LATER_STAGE', f'stage {identity!r} does not come before this one', location,
                        available=ids[:before])
        return index

    def describe(self, index):
        """A stage as checked: its adaptor, its resolved document and its declared outputs."""
        if index not in self.described:
            stage = self.document['stages'][index]
            adaptor = self.adaptors[stage['document']['version']]
            resolved = self.at(self.pointer_of(index))
            location = self.pointer_of(index)
            adaptor.check(resolved, location)
            chosen = {location + place: self.select(index, place, name, values)
                      for place, name, values in adaptor.selections(resolved, location, self.fact)}
            if chosen:      # read the document again, so that whatever reads such a place reads the sweep
                self.cache = {pointer: value for pointer, value in self.cache.items()
                              if self.stage_at(pointer) != index} | chosen
                resolved = self.at(location)
            self.described[index] = (adaptor, resolved, adaptor.outputs(resolved, location))
        return self.described[index]

    def fact(self, stage, name):
        """What an earlier stage declares of one of its outputs."""
        return self.outputs([entry['id'] for entry in self.document['stages']].index(stage))[name]

    def select(self, index, place, name, values):
        """A place in a stage's document that its adaptor says stands for several values is a
        sweep inside that stage. Its length may arrive late: until the values are known the
        place stands as written, as one value. Gives what is read at that place."""
        pointer = self.pointer_of(index) + place
        values = self.told.get((self.document['stages'][index]['id'], place), values)
        if values is None:
            self.late.setdefault(index, []).append(place)
            self.sweeps.late.add(pointer)
            values = [self.at(pointer)]
        self.sweeps.add(pointer, len(values), pointer)
        self.named[pointer] = {name: values}
        return self.swept(pointer, values)

    def outputs(self, index):
        return self.describe(index)[2]

    def produced(self, index, name, location=None):
        """The output `name` of a stage, as a value that exists once its job has run."""
        identity = self.document['stages'][index]['id']
        declared = self.outputs(index)
        if not isinstance(name, str) or name not in declared:
            raise Fault('UNKNOWN_OUTPUT', f'stage {identity!r} declares no output {name!r}',
                        location or self.pointer_of(index), available=sorted(declared))
        output = declared[name]
        return Late(output['type'] if 'value' in output else STRING, [('output', identity, name)],
                    lambda context: context.output(identity, name), output)

    # Markers

    def resolve(self, value, pointer):
        if isinstance(value, list):
            return [self.at(f'{pointer}/{index}') for index in range(len(value))]
        if not isinstance(value, dict):
            return value
        for marker, handler in (('$document', self.document_marker), ('$expr', self.expr_marker),
                                ('$sweep', self.sweep_marker), ('$analytic', self.analytic_marker),
                                ('$artifact', self.artifact_marker)):
            if marker in value:
                return handler(value, pointer)
        return {key: self.at(f'{pointer}/{escape(key)}') for key in value}

    def only(self, value, pointer, *keys):
        if set(value) - set(keys):
            raise Fault('INVALID_MARKER', f'{keys[0]} takes only {list(keys)}', pointer,
                        unexpected=sorted(set(value) - set(keys)))

    def document_marker(self, value, pointer):
        self.only(value, pointer, '$document')
        return self.at(absolute(value['$document'], pointer), pointer)

    def expr_marker(self, value, pointer):
        self.only(value, pointer, '$expr')
        if not isinstance(value['$expr'], str):
            arguments = self.at(pointer + '/$expr')
            needs = frozenset().union(*[late.needs for late in lates(arguments)])
            if not needs:
                return composition.evaluate(arguments, pointer)
            return Late(UNKNOWN, needs, lambda context: composition.evaluate(realise(arguments, context), pointer))
        try:
            checked = expr.check(value['$expr'], _Names(self, self.stage_at(pointer)))
            if not checked.dependencies:
                return expr.to_json(expr.evaluate(checked))
        except expr.ExprFault as fault:
            raise self.expression_fault(fault, pointer) from None

        def read(context):
            try:
                return expr.to_json(expr.evaluate(checked, context=context))
            except expr.ExprFault as fault:
                raise self.expression_fault(fault, pointer) from None
        return Late(checked.type, checked.dependencies, read)

    def expression_fault(self, fault, pointer):
        return Fault(fault.code, fault.message, pointer, position=fault.position, length=fault.length,
                     **fault.observed)

    def sweep_marker(self, value, pointer):
        self.only(value, pointer, '$sweep', 'path')
        own = self.pointer_of(self.stage_at(pointer))
        for base in dict.fromkeys((own, '')):
            if isinstance(value['$sweep'], str) and value['$sweep'] in self.declared[base]:
                path = value.get('path', [])
                if not isinstance(path, Iterable) or any(not isinstance(part, Hashable) for part in path):
                    raise Fault('INVALID_MARKER', 'a sweep path is a list of keys or indices', pointer)
                return self.swept(*self.declared[base][value['$sweep']], path, pointer)
        raise Fault('UNKNOWN_SWEEP', f'there is no sweep {value["$sweep"]!r}', pointer,
                    available=sorted({*self.declared[own], *self.declared['']}))

    def analytic_marker(self, value, pointer):
        self.only(value, pointer, '$analytic')
        stage = self.stage_at(pointer)
        owner = '' if stage is None else self.document['stages'][stage]['id'] + '/'
        identity, values = self.sweeps.analytic(owner, pointer, value['$analytic'])
        self.named.setdefault(identity, {})[tokens(pointer, pointer)[-1]] = values
        return self.swept(identity, values)

    def artifact_marker(self, value, pointer):
        self.only(value, pointer, '$artifact', 'name', 'index')
        index = self.index_of(value['$artifact'], self.stage_at(pointer), pointer)
        names = list(self.outputs(index))
        if ('name' in value) == ('index' in value):
            raise Fault('INVALID_MARKER', '$artifact takes the name of an output, or its index', pointer,
                        available=names)
        if 'index' in value:
            if type(value['index']) is not int or not 0 <= value['index'] < len(names):
                raise Fault('UNKNOWN_OUTPUT', f'stage {value["$artifact"]!r} has no output {value["index"]!r}',
                            pointer, available=names)
            return self.produced(index, names[value['index']], pointer)
        return self.produced(index, value['name'], pointer)
