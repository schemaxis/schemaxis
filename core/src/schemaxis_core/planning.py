# Copyright (C) 2026 David L. F. Gaden.
"""Layer 3, inspection: a template and parameters become a checked plan. Nothing is started.

The same pass checks the workflow and produces the plan: its sweeps, its
states and its jobs. A job is one stage at one combination of what that stage
reads, so states that give a stage the same document share one job. The plan
also fixes the order the states run in (layer 2, policy 6), which needs only
the shape of the workflow.
"""
import copy
import hashlib
import json

from . import adaptors as registry
from .faults import Fault
from .lookup import IDENTIFIER, SECTIONS, Context, Late, Lookup, escape, kind, lates, tokens
from .naming import key, writable
from .expr.values import UNKNOWN
from .resources import BUDGET, JOB, SHARED, budget, cpus, machine_memory, site_settings

WORKFLOW = 'schemaxis.workflow/2'
PARAMETERS = 'schemaxis.parameters/1'
KEYS = {'version', 'stages', 'execution', 'maxStates', 'sweeps', *SECTIONS}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def validate(template, available):
    """The shape of the workflow itself; each document is its adaptor's to check."""
    if not isinstance(template, dict) or template.get('version') != WORKFLOW:
        raise Fault('INVALID_WORKFLOW', f'a workflow is a dictionary with version {WORKFLOW!r}', '/version')
    if set(template) - KEYS:
        raise Fault('INVALID_WORKFLOW', f'unexpected keys {sorted(set(template) - KEYS)}', '', allowed=sorted(KEYS))
    for section in SECTIONS:
        if not isinstance(template.get(section, {}), dict):
            raise Fault('INVALID_WORKFLOW', f'{section} maps names to values', '/' + section)
    limit = template.get('maxStates', 1)
    if type(limit) is not int or limit < 1:
        raise Fault('INVALID_WORKFLOW', 'maxStates is a positive whole number', '/maxStates')
    stages = template.get('stages')
    if not isinstance(stages, list) or not stages:
        raise Fault('INVALID_WORKFLOW', 'stages is a list with at least one stage', '/stages')
    seen = set()
    for index, stage in enumerate(stages):
        place = f'/stages/{index}'
        if not isinstance(stage, dict) or set(stage) - {'id', 'document', 'execution'}:
            raise Fault('INVALID_STAGE', 'a stage has an id, a document and optionally execution', place)
        identity = stage.get('id')
        if not isinstance(identity, str) or not IDENTIFIER.fullmatch(identity) or identity in seen:
            raise Fault('INVALID_STAGE', 'a stage needs an id of its own: letters, digits and _', place + '/id')
        seen.add(identity)
        document = stage.get('document')
        if (not isinstance(document, dict) or not isinstance(document.get('version'), str)
                or document['version'] not in available):
            raise Fault('UNKNOWN_DOCUMENT_VERSION', 'no installed adaptor handles this document version',
                        place + '/document/version', available=sorted(available))
        budget(stage.get('execution', {}), place + '/execution', JOB)
    budget(template.get('execution', {}), '/execution', BUDGET)


def variables(template):
    """The default as authored and its type for each variable a parameter can replace.
    A fault in one default stays with that variable. No jobs are planned or started."""
    available = registry.installed()
    validate(template, available)
    document = copy.deepcopy(template)
    rows = []
    for section in SECTIONS:
        for name, default in document.get(section, {}).items():
            lookup = Lookup(document, available)
            row = {'section': section, 'name': name, 'default': default}
            try:
                row['type'] = kind(lookup.at(f'/{section}/{escape(name)}'))
            except Fault as fault:
                row.update(type=UNKNOWN, problem=fault.to_dict())
            rows.append(row)
    return rows


def bind(template, parameters):
    """The template with the parameters put in place. A parameter replaces a variable the
    template already has; the template's own value is the default and fixes the type."""
    document = copy.deepcopy(template)
    replaced = []
    if parameters is None:
        return document, replaced
    if not isinstance(parameters, dict) or parameters.get('version') != PARAMETERS or set(parameters) - {
            'version', 'execution', *SECTIONS}:
        raise Fault('INVALID_PARAMETERS', f'parameters is a dictionary with version {PARAMETERS!r} and any of '
                    + ', '.join(SECTIONS), '/version')
    if 'execution' in parameters:
        limits = budget(parameters['execution'], '/execution', BUDGET)
        document['execution'] = {**document.get('execution', {}), **limits}
    for section in SECTIONS:
        values = parameters.get(section, {})
        if not isinstance(values, dict):
            raise Fault('INVALID_PARAMETERS', f'{section} maps names to values', '/' + section)
        for name, value in values.items():
            if name not in document.get(section, {}):
                raise Fault('UNKNOWN_PARAMETER', f'the template has no {section} variable {name!r}',
                            f'/{section}/{name}', available=sorted(document.get(section, {})))
            document[section][name] = copy.deepcopy(value)
            replaced.append(f'/{section}/{name.replace("~", "~0").replace("/", "~1")}')
    return document, replaced


def checked_lookup(template, parameters, available, told=None):
    """Bind parameters and check their types without checking or scheduling all the stages."""
    validate(template, available)
    document, replaced = bind(template, parameters)
    validate(document, available)
    lookup = Lookup(document, available, told)
    if replaced:
        defaults = Lookup(copy.deepcopy(template), available)
        for pointer in replaced:
            expected, actual = kind(defaults.at(pointer)), kind(lookup.at(pointer))
            if expected != actual and UNKNOWN not in (expected, actual):
                raise Fault('PARAMETER_TYPE', f'this parameter is {actual}; the template expects {expected}',
                            pointer, expected=expected, actual=actual)
    return lookup


class Stage:
    def __init__(self, index, identity, adaptor, resolved, outputs, execution):
        self.index, self.id, self.adaptor, self.resolved, self.outputs = index, identity, adaptor, resolved, outputs
        self.execution = execution
        found = list(lates(resolved))
        self.sweeps = set().union(*[late.sweeps for late in found])
        self.needs = set().union(*[late.stages for late in found])


class Job:
    def __init__(self, identity, stage, needs):
        self.id, self.stage, self.needs, self.states = identity, stage, needs, []
        self.properties = {}    # what its outputs' names say: the value of each sweep that reaches it
        self.values = []        # every set of values, as given, of the sweeps that reach it and lead to it

    def to_dict(self):
        return {'id': self.id, 'stage': self.stage.id, 'states': self.states, 'needs': self.needs,
                'properties': self.properties, 'sweepValues': self.values}


class Plan:
    """A checked workflow: its stages, the sweeps in digit order, the states and the jobs."""

    def __init__(self, template, parameters, available=None, told=None, site=None):
        self.adaptors = registry.installed() if available is None else available
        self.template, self.parameters = template, parameters
        self.problems, self.stages, self.jobs, self.job_of = [], [], {}, {}
        self.order, self.states, self.sequence = [], 0, []
        self.warnings, self.conversions = [], []
        self.pending = set()    # the stages that wait for the length of a sweep
        try:
            self.lookup = checked_lookup(template, parameters, self.adaptors, told)
            self.document = self.lookup.document
            self.site = site_settings() if site is None else site
            self.document['execution'] = {**self.site[0], **self.document.get('execution', {})}
        except Fault as fault:
            self.problems.append(fault)
            return
        for index in range(len(self.document['stages'])):
            try:
                self.stages.append(self.stage(index))
            except Fault as fault:
                if (fault.code, fault.location) not in {(known.code, known.location) for known in self.problems}:
                    self.problems.append(fault)
        if not self.problems:
            try:
                self.schedule()
            except Fault as fault:
                self.problems.append(fault)

    def stage(self, index):
        authored = self.document['stages'][index]
        adaptor, resolved, outputs = self.lookup.describe(index)
        location = self.lookup.pointer_of(index)
        for place, value, accepted in adaptor.accepts(resolved, location):
            produced = value.output if isinstance(value, Late) else None
            if produced is not None and not registry.fits(produced['type'], accepted):
                resolved = self.convert(resolved, location, place, value, accepted)
        defaults, adaptors = self.site
        execution = {key: defaults[key] for key in SHARED if key in defaults}
        execution.update(adaptors.get(adaptor.version, {}))
        for layer in (self.template, authored, self.parameters or {}):
            execution.update({key: value for key, value in layer.get('execution', {}).items()
                              if key in SHARED or layer is authored})
        if 'ranks' in execution:
            ranks = int(execution['ranks'])
            if ranks > 1 and not hasattr(adaptor, 'parallel'):
                raise Fault('PARALLEL_UNSUPPORTED', 'This adaptor cannot launch multiple ranks.',
                            f'/stages/{index}/execution/ranks')
            if execution.setdefault('cpus', ranks) < ranks:
                raise Fault('INVALID_EXECUTION', 'Reserve at least one CPU per rank.', f'/stages/{index}/execution/cpus')
        stage = Stage(index, authored['id'], adaptor, resolved, outputs, execution)
        ids = [entry['id'] for entry in self.document['stages']]
        later = sorted(need for need in stage.needs if ids.index(need) >= index)
        if later:
            raise Fault('LATER_STAGE', f'this stage reads the output of {later}, which does not come before it',
                        location, stages=later)
        allowed = {'cpus': self.budget['cpus'], 'memoryMB': self.document.get('execution', {}).get('memoryMB')}
        for key, limit in allowed.items():
            needed = stage.execution.get(key, 1 if key == 'cpus' else 0)
            if limit is not None and needed > limit:
                raise Fault('JOB_EXCEEDS_BUDGET', f'one job of this stage needs more {key} than the run is allowed',
                            f'/stages/{index}/execution/{key}', needed=needed, allowed=limit)
        return stage

    def convert(self, resolved, location, place, value, accepted):
        """Ask the producer for an unambiguous equivalent, changing only this input."""
        _, identity, name = next(iter(value.needs))
        source = next((stage for stage in self.stages if stage.id == identity), None)
        choices = {}
        if source and hasattr(source.adaptor, 'representations'):
            choices = source.adaptor.representations(source.resolved, name)
        matches = [key for key, kind in choices.items() if registry.fits(kind, accepted)]
        if len(matches) != 1:
            raise Fault('TYPE_MISMATCH', 'this input needs exactly one compatible output representation',
                        place, produced=value.output['type'], accepted=accepted, alternatives=matches)
        alternative = matches[0]
        if alternative not in source.outputs:
            names = [*source.outputs, alternative]
            updated = source.adaptor.with_outputs(source.resolved, names)
            pointer = self.lookup.pointer_of(source.index)
            source.adaptor.check(updated, pointer)
            declared = source.adaptor.outputs(updated, pointer)
            if (any(declared.get(key) != spec for key, spec in source.outputs.items())
                    or declared.get(alternative, {}).get('type') != choices[alternative]):
                raise Fault('INVALID_CONVERSION', 'the producer changed an output or omitted the requested one', place)
            source.resolved, source.outputs = updated, declared
            self.lookup.described[source.index] = source.adaptor, updated, declared
        replacement = self.lookup.produced(source.index, alternative)
        path = tokens(place[len(location):], place)
        self.conversions.append({'stage': identity, 'from': name, 'to': alternative, 'input': place})
        return replace_input(resolved, path, value, replacement, place)

    @property
    def budget(self):
        given = self.document.get('execution', {})
        cpu_limit = given.get('cpus', cpus())
        return {'maxWorkers': max(1, int(given.get('maxWorkers', cpu_limit))), 'cpus': cpu_limit,
                'memoryMB': given.get('memoryMB', machine_memory())}

    def position(self, state):
        return self.lookup.sweeps.position(self.order, state)

    def schedule(self):
        """Number the states and find the jobs: one per stage and distinct document."""
        reached = {}
        for stage in self.stages:
            reached[stage.id] = stage.sweeps.union(*[reached[need] for need in stage.needs])
        self.order = self.lookup.sweeps.used(set().union(*reached.values()))
        self.pending = {stage for stage, sweeps in reached.items() if sweeps & self.lookup.sweeps.late}
        self.states = self.lookup.sweeps.count(self.order)
        self.sequence = self.ordered()
        for section in SECTIONS:
            for pointer in series_pointers(self.document.get(section, {}), '/' + section):
                if pointer not in self.lookup.cache:
                    self.warnings.append(f'Unused series {pointer}. No stage reads it, so it adds no states.')
        for sweep, length in self.lookup.sweeps.lengths.items():
            if sweep not in self.order and length > 1:
                names = ', '.join(self.lookup.named[sweep])
                self.warnings.append(f'Unused sweep {sweep} ({names}, {length} values). No stage reads it, '
                                     f'so it adds no states. This study has {self.states} planned states.')
        for state in self.sequence:
            context = Context(self.position(state))
            upstream = {}
            for stage in self.stages:
                needs = {need: upstream[need] for need in sorted(stage.needs)}
                identity = digest([stage.id, stage.adaptor.version, self.sketch(stage.resolved, context, needs)])[:12]
                job = self.jobs.setdefault(identity, Job(identity, stage, needs))
                job.states.append(state)
                upstream[stage.id] = self.job_of[state, stage.index] = identity
        seen = set()
        for job in self.jobs.values():
            job.states.sort()
            reaching = [sweep for sweep in self.order if sweep in reached[job.stage.id]]
            places = [tuple(self.position(state)[sweep] for sweep in reaching) for state in job.states]
            for place in dict.fromkeys(places):
                given, shown = {}, {}
                for sweep, index in zip(reaching, place):
                    for name, values in self.lookup.named[sweep].items():
                        name = key(name, given)
                        given[name] = values[index]
                        shown[name] = values[index] if writable(values[index]) else index
                job.properties = job.properties or shown
                job.values.append(given)
            if (job.stage.id, digest(job.properties)) in seen:
                job.properties['job'] = job.id
            seen.add((job.stage.id, digest(job.properties)))

    def ordered(self):
        """Policy 6: the order the states run in. A sweep that reaches an early stage makes
        every later stage run again, so it changes least often. Sweeps that first reach the
        same stage are ordered by where they land in it, as its adaptor says (`levels`);
        those that land at the same level keep the order of their digits."""
        first = {}
        for stage in self.stages:
            level = {}
            for value, depth in stage.adaptor.levels(stage.resolved, self.lookup.pointer_of(stage.index)):
                for late in lates(value):
                    level.update({sweep: min(depth, level.get(sweep, depth)) for sweep in late.sweeps})
            for sweep in stage.sweeps:
                first.setdefault(sweep, (stage.index, level.get(sweep, 0)))
        slowest = sorted(reversed(self.order), key=first.get)
        return sorted(range(self.states), key=lambda state: [self.position(state)[sweep] for sweep in slowest])

    def sketch(self, tree, context, upstream):
        """A stage's document at one state as far as it is known before anything runs."""
        if isinstance(tree, Late):
            if not tree.stages:
                return tree.read(context)
            return {'$late': sorted(map(list, tree.needs)), 'jobs': [upstream[stage] for stage in sorted(tree.stages)],
                    'position': [context.position[sweep] for sweep in sorted(tree.sweeps)]}
        if isinstance(tree, dict):
            return {key: self.sketch(value, context, upstream) for key, value in tree.items()}
        if isinstance(tree, list):
            return [self.sketch(value, context, upstream) for value in tree]
        return tree

    def to_dict(self):
        lengths, late = self.lookup.sweeps.lengths, self.lookup.sweeps.late
        return {'conversions': self.conversions,
                'execution': {stage.id: stage.execution for stage in self.stages if stage.execution},
                'sweeps': [{'id': identity, 'length': None if identity in late else lengths[identity]}
                           for identity in self.order],
                'states': self.states, 'runOrder': self.sequence, 'warnings': self.warnings,
                'jobs': [job.to_dict() for job in self.jobs.values()]}


def series_pointers(value, pointer):
    """Find written series without evaluating unused expressions or expanding literal values."""
    if isinstance(value, dict):
        if '$analytic' in value:
            yield pointer
            return
        entries = value.items()
    elif isinstance(value, list):
        entries = enumerate(value)
    else:
        return
    for name, child in entries:
        yield from series_pointers(child, f'{pointer}/{escape(name)}')


def replace_input(data, path, original, replacement, place):
    """Copy the path to one receiving port, preserving shared references elsewhere."""
    if not path:
        if data is not original:
            raise Fault('INVALID_CONVERSION', 'the declared port does not identify the receiving input', place)
        return replacement
    result = data.copy()
    key = int(path[0]) if isinstance(result, list) else path[0]
    result[key] = replace_input(data[key], path[1:], original, replacement, place)
    return result
