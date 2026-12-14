# Copyright (C) 2026 David L. F. Gaden.
"""The open-source adaptors. Each is an application's Schemaxis vocabulary in two halves:
`__init__.py` runs in the engine's process and never imports the application (layer 3:
checking, outputs, accepted types, where the application is); `inside.py` runs in the
application's own Python and carries a job's document out (layer 2).
"""
import os
import shutil

from schemaxis_core import Adaptor, Fault, Late
from schemaxis_core.expr.values import SCALAR, STRING, UNKNOWN
from schemaxis_core.lookup import SECTIONS
from schemaxis_core.schemas import array, node, record, variants

from .native import select

HERE = os.path.dirname(os.path.abspath(__file__))
SHARED = {'version', 'sweeps', *SECTIONS}


def number(value, location):
    """A positive number, now or once a state is chosen."""
    late = isinstance(value, Late) and value.type in (SCALAR, UNKNOWN)
    if not late and (type(value) not in (int, float) or value <= 0):
        raise Fault('INVALID_OPTION', 'this option is a positive number', location)


def text(value, location):
    late = isinstance(value, Late) and value.type in (STRING, UNKNOWN)
    if not late and (not isinstance(value, str) or not value):
        raise Fault('INVALID_OPTION', 'this option is text', location)


def keys(document, location, allowed):
    if set(document) - allowed - SHARED:
        raise Fault('INVALID_DOCUMENT', f'unexpected keys {sorted(set(document) - allowed - SHARED)}', location,
                    allowed=sorted(allowed))


def validator(spec):
    """The checks for dimensions and text in the solid and meshing vocabularies."""
    return {'number': number, 'text': text, 'file': text}[spec['type']]


def filters(vocabulary, validate=validator):
    """Derive the checks for nodes from the same declarations used for discovery."""
    return {name: ({option: (validate(spec), spec.get('required', False))
                    for option, spec in operation['options'].items()}, tuple(operation.get('inputs', {})))
            for name, operation in vocabulary.items()}


def node_list(vocabulary):
    """The non-empty list of nodes shared by the pipeline documents."""
    return array(variants(vocabulary, 'filter', {'id': {'type': 'string'}}, ports=True), 1)


def solid_pipeline(title, vocabulary):
    """A pipeline in millimetres that hands on one selected node."""
    return record({'units': {'const': 'mm', 'default': 'mm'}, 'nodes': node_list(vocabulary), 'output': node()},
                  ['nodes', 'output'], title=title)


def node_operations(adaptor, vocabulary):
    """Layer 3: declare how each operation fits into a document's nodes."""
    for name, definition in vocabulary.items():
        inputs, options = definition.get('inputs', {}), definition['options']
        kind = 'filter' if inputs else 'source'
        if any(spec['type'] in ('file', 'files') for spec in options.values()):
            kind = 'reader'
        fragment = {'id': '<node ID>', 'filter': name}
        if inputs:
            fragment['inputs'] = {port: ['<upstream node ID>'] if isinstance(native, dict) else '<upstream node ID>'
                                  for port, native in inputs.items()}
        required = {key: f'<{spec["type"]}>' for key, spec in options.items() if spec.get('required')}
        if required:
            fragment['options'] = required
        yield {'adaptor': adaptor, 'kind': kind, 'name': name, 'definition': definition,
               'collection': 'nodes', 'fragment': fragment}


def nodes(document, location, filters, multiple=None):
    """Check a document's `nodes`. Each has an id of its own, a filter this adaptor knows,
    that filter's options, and inputs that name earlier nodes. `filters` maps a filter to
    its options (each with the check of its value, and whether it is required) and inputs.
    `multiple` lists the ports on each filter that take a non-empty list of nodes."""
    entries = document.get('nodes')
    if not isinstance(entries, list) or not entries:
        raise Fault('INVALID_DOCUMENT', 'nodes is a list with at least one node', location + '/nodes')
    seen = {}
    for index, node in enumerate(entries):
        place = f'{location}/nodes/{index}'
        if (not isinstance(node, dict) or set(node) - {'id', 'filter', 'options', 'inputs'}
                or not isinstance(node.get('id'), str) or node['id'] in seen):
            raise Fault('INVALID_NODE', 'a node has an id of its own, a filter and optionally options and inputs',
                        place)
        if not isinstance(node.get('filter'), str) or node['filter'] not in filters:
            raise Fault('UNKNOWN_FILTER', f'this adaptor has no filter {node.get("filter")!r}', place + '/filter',
                        available=sorted(filters))
        options, inputs = filters[node['filter']]
        given = node.get('options', {})
        required = {name for name, (_, needed) in options.items() if needed}
        if not isinstance(given, dict) or set(given) - set(options) or required - set(given):
            raise Fault('INVALID_OPTION', f'{node["filter"]} takes the options {sorted(options)}', place + '/options',
                        required=sorted(required))
        for name, value in given.items():
            options[name][0](value, f'{place}/options/{name}')
        joined = node.get('inputs', {})
        repeated = (multiple or {}).get(node['filter'], ())
        if not isinstance(joined, dict) or set(joined) != set(inputs) or any(
                not earlier(source, seen, name in repeated) for name, source in joined.items()):
            raise Fault('INVALID_INPUT', f'{node["filter"]} takes the inputs {list(inputs)}, each an earlier node',
                        place + '/inputs', available=sorted(seen))
        seen[node['id']] = node
    return seen


def earlier(source, seen, multiple):
    """Whether a port names earlier nodes in the required form."""
    if multiple:
        return isinstance(source, list) and bool(source) and all(earlier(item, seen, False) for item in source)
    return isinstance(source, str) and source in seen


class Application(Adaptor):
    """An application with a Python of its own, kept open by the core. `variable` is the
    environment variable by which the user says where it is, `programs` the names it has
    on the search path and `places` where it is usually installed."""

    variable, programs, places = None, (), ()

    @property
    def inside(self):
        return os.path.join(HERE, type(self).__module__.rsplit('.', 1)[-1], 'inside.py')

    def defaults(self):
        """Possible program names in the current search path, then site defaults."""
        return (*self.programs, *self.places)

    def candidates(self):
        """Executable paths in discovery order, preserving venv and wrapper names."""
        chosen = os.environ.get(self.variable)
        looked = [chosen] if chosen else list(self.defaults())
        paths = {}
        for program in looked:
            places = [None] if os.path.dirname(program) else os.get_exec_path()
            for place in places:
                found = shutil.which(program, path=place)
                if found:
                    paths[os.path.abspath(found)] = None
                    if chosen:
                        return list(paths)
        if not paths:
            raise Fault('APPLICATION_NOT_FOUND', f'{type(self).__name__} was not found on this machine; set '
                        f'{self.variable} to its {self.programs[0]}', '', looked=looked)
        return list(paths)

    def locate(self, document=None):
        """Resolve a launch path without a version probe when readiness is disabled."""
        return {'program': self.candidates()[0]}

    def readiness(self, document, cache):
        """Check each installation once per request, using its own Python."""
        return select(self, self.candidates(), cache)
