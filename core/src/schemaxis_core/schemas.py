# Copyright (C) 2026 David L. F. Gaden.
"""Layer 3, design 5.3. Generate authoring schemas from document skeletons and
operation declarations. The check still decides what a workflow means."""
from copy import deepcopy

from .adaptors import installed
from .faults import Fault
from .lookup import SECTIONS
from .planning import PARAMETERS, WORKFLOW
from .resources import BUDGET, JOB, SWITCHES


def record(fields, required=(), **keywords):
    """An object with just these fields, some of which must be present."""
    return {'type': 'object', 'properties': fields, 'required': list(required),
            'additionalProperties': False, **keywords}


def array(items, minimum=0, maximum=None):
    """A list with bounds on the number of entries."""
    result = {'type': 'array', 'items': items, 'minItems': minimum}
    if maximum is not None:
        result['maxItems'] = maximum
    return result


def ref(name):
    """A shared definition in the enclosing schema."""
    return {'$ref': '#/$defs/' + name}


def value(literal):
    """An authored value can be given directly or by a marker."""
    if ref('marker') in literal.get('anyOf', []):
        return literal
    return {'anyOf': [literal, ref('marker')]}


def node():
    """The name of an earlier node."""
    return {**value(ref('node')), 'x-schemaxis-type': 'node'}


def option(spec):
    """An option's authored values and guidance from its declaration."""
    kind = spec['type']
    literal = ref(kind if kind in TYPES else 'variable')
    if kind == 'choice':
        literal = {'enum': spec['choices']}
    elif kind == 'files' and not spec.get('series'):
        literal['maxItems'] = 1
    result = {**value(literal), 'description': spec['meaning'], 'x-schemaxis-type': kind}
    if 'pick' in spec:
        result['x-schemaxis-pick'] = spec['pick']
    if 'default' in spec:
        result['default'] = spec['default']
    return result


def options(specs):
    """The fields an operation accepts and which of them must be given."""
    return record({name: option(spec) for name, spec in specs.items()},
                  [name for name, spec in specs.items() if spec.get('required')])


def variants(vocabulary, discriminator, fields=None, *, inline=False, ports=False):
    """One branch per operation. Every branch needs the supplied common fields.
    Inline options sit beside the discriminator. Ports name one or more earlier nodes."""
    common = {key: value(field) for key, field in (fields or {}).items()}
    branches = []
    for name, definition in vocabulary.items():
        properties = {**common, discriminator: {'const': name}}
        required = list(properties)
        settings = options(definition.get('options', {}))
        if inline:
            properties.update(settings['properties'])
            required.extend(settings['required'])
        else:
            properties['options'] = value(settings)
            if settings['required']:
                required.append('options')
        if ports:
            inputs = {port: value(array(node(), 1)) if isinstance(target, dict) else node()
                      for port, target in definition.get('inputs', {}).items()}
            properties['inputs'] = value(record(inputs, inputs))
            if inputs:
                required.append('inputs')
        branches.append(record(properties, required, description=definition['meaning']))
    deferred = {**common, discriminator: ref('marker')}
    return {'anyOf': [{'oneOf': branches}, ref('marker'),
                      record(deferred, deferred, additionalProperties=ref('variable'))]}


def types():
    """The literal shapes of option values and the words used to explain them."""
    number, integer, text = value(ref('number')), value(ref('integer')), value(ref('text'))
    field = {'type': 'array', 'prefixItems': [value({'enum': ['POINTS', 'CELLS']}), text],
             'minItems': 2, 'maxItems': 2}
    camera = record({'direction': value(ref('vector')), 'up': value(ref('vector'))}, ['direction', 'up'])
    return {
        'node': {'type': 'string', 'description': 'The identifier of an earlier node.'},
        'text': {'type': 'string', 'minLength': 1, 'description': 'Non-empty text.'},
        'file': {**ref('text'), 'description': 'A file name.'},
        'mesh': {**ref('text'), 'description': 'A mesh file name.'},
        'path': {**ref('text'), 'description': 'A path relative to the case.'},
        'time': {**ref('text'), 'description': 'A time directory name, such as "0.5".'},
        'value': {'anyOf': [ref('text'), ref('number')], 'description': 'Non-empty text or a number.'},
        'boolean': {'type': 'boolean', 'description': 'True or false.'},
        'integer': {'type': 'integer', 'description': 'A whole number.'},
        'number': {'type': 'number', 'description': 'A number.'},
        'choice': {'type': 'string', 'description': 'One of the listed choices.'},
        'names': {**array(text, 1), 'description': 'A non-empty list of names.'},
        'numbers': {**array(number, 1), 'description': 'A non-empty list of numbers.'},
        'files': {**array(value(ref('file')), 1), 'description': 'One file name in a list, or several for a series.'},
        'vector': {**array(number, 3, 3), 'description': 'Three numbers.'},
        'range': {**array(number, 2, 2), 'description': 'A pair of numbers.'},
        'extent': {**array(integer, 6, 6), 'description': 'Six integer indices, lower and upper per direction.'},
        'field': {**field, 'description': '["POINTS", "name"] or ["CELLS", "name"].'},
        'colour': {'anyOf': [ref('text'), ref('field')], 'description': 'A cell field name or a field pair.'},
        'camera': {**camera, 'description': 'A direction vector and an up vector.'},
        'size': {**array(value({'type': 'integer', 'minimum': 1}), 2, 2),
                 'description': 'Two positive integers, width and height in pixels.'}}


TYPES = types()


def markers():
    """The marker forms resolved by lookup, shared by all authoring schemas."""
    text = {'type': 'string'}
    index = {'type': 'integer', 'minimum': 0}
    composed = record({'op': text, 'args': array({}, 2, 2), 'conflict': {'enum': ['left', 'right', 'error']}},
                      ['op', 'args'])
    series = record({'type': {'const': 'values'}, 'values': array({}, 1), 'sync': ref('text')}, ['type', 'values'])
    linear = record({'type': {'const': 'linear'}, 'start': {}, 'end': {}, 'count': {'type': 'integer', 'minimum': 1},
                     'sync': ref('text')}, ['type', 'start', 'end', 'count'])
    return {'oneOf': [
        record({'$expr': {'anyOf': [text, composed]}}, ['$expr']),
        record({'$document': {'type': 'string', 'pattern': r'^(?:/|\./|\.\./)'}}, ['$document']),
        record({'$artifact': text, 'name': text}, ['$artifact', 'name']),
        record({'$artifact': text, 'index': index}, ['$artifact', 'index']),
        record({'$sweep': text, 'path': array({'anyOf': [text, index]})}, ['$sweep']),
        record({'$analytic': {'oneOf': [series, linear]}}, ['$analytic'])]}


def sections(sweeps=True):
    """Shared variables, and optionally named sweep parameters."""
    fields = {name: {'type': 'object', 'additionalProperties': ref('variable')} for name in SECTIONS}
    if sweeps:
        fields['sweeps'] = array(record({'name': {'type': 'string'}, 'values': array({}, 1)}, ['name', 'values']))
    return fields


def document(adaptor):
    """Complete an adaptor's skeleton with the shared document fields."""
    skeleton = getattr(adaptor, 'skeleton', None)
    shape = skeleton() if skeleton else None
    if shape is None:
        return None
    reserved = sorted({'$id', '$schema', '$defs'} & shape.keys())
    if reserved:
        raise Fault('INVALID_SKELETON', 'schema-root keywords are reserved by the core',
                    version=adaptor.version, reserved=reserved)
    fields = {key: value(field) for key, field in shape['properties'].items()}
    return {**shape, 'properties': {'version': {'const': adaptor.version}, **sections(), **fields},
            'required': ['version', *shape['required']]}


def execution(keys):
    """An execution layer, with run limits or per-job reservations."""
    limits = {name: {'type': 'number', 'exclusiveMinimum': 0} for name in keys}
    for name in keys:
        if name in SWITCHES:
            limits[name] = {'type': 'boolean'}
        elif name in ('ranks', 'maxWorkers'):
            limits[name] = {'type': 'integer', 'minimum': 1}
    return record(limits)


def workflow(available):
    """A stage can hold any installed document, even one without a published skeleton."""
    documents = [document(adaptor) or record({'version': {'const': version}}, ['version'], additionalProperties=True)
                 for version, adaptor in available.items()]
    stage = record({'id': {'type': 'string', 'pattern': '^[A-Za-z_][A-Za-z0-9_]*$'},
                    'document': {'oneOf': documents},
                    'execution': execution(JOB)}, ['id', 'document'])
    return record({'version': {'const': WORKFLOW}, **sections(), 'stages': array(stage, 1),
                   'maxStates': {'type': 'integer', 'minimum': 1}, 'execution': execution(BUDGET)},
                  ['version', 'stages'], title='Workflow')


def schema(version):
    """A fresh authoring schema for a document version, or None where unavailable."""
    if version == PARAMETERS:
        shape = record({'version': {'const': PARAMETERS}, **sections(False), 'execution': execution(BUDGET)}, ['version'], title='Parameters')
    else:
        available = installed()
        shape = workflow(available) if version == WORKFLOW else document(available.get(version))
    if shape is None:
        return None
    marker = markers()
    names = sorted({branch['required'][0] for branch in marker['oneOf']})
    variable = {'anyOf': [ref('marker'), {'type': ['null', 'boolean', 'number', 'string']}, array(ref('variable')),
                          {'type': 'object', 'propertyNames': {'not': {'enum': names}},
                           'additionalProperties': ref('variable')}]}
    return deepcopy({'$schema': 'https://json-schema.org/draft/2020-12/schema',
                     '$defs': {**TYPES, 'marker': marker, 'variable': variable}, **shape})
