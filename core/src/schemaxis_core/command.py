# Copyright (C) 2026 David L. F. Gaden.
"""The console-command adaptor: any program on the machine as one stage of a workflow.

    {"version": "schemaxis.command/1",
     "command": ["m4", "-DHEIGHT=5", "box.m4"],
     "inputs":  {"box.m4": "templates/box.m4"},
     "stdout":  "box.txt",
     "outputs": {"text": {"path": "box.txt", "type": "text"}}}

The command runs in the job's own folder. `inputs` names the files put into
that folder before it starts and where each comes from: a path, or another
stage's output. An input may say what the command changes in it, as `true` or
as a list of names and folders (`"changes": ["system", "*/boundary"]`): those
are the job's own copies, and everything else is linked. `outputs` names the
files it leaves there.
"""
import os
import shutil

from .adaptors import Adaptor, declared, relative
from .expr.functions import text
from .expr.values import SCALAR, STRING, UNKNOWN
from .faults import Fault
from .lookup import SECTIONS, Late, escape
from .schemas import array, record, ref, value

KEYS = {'version', 'command', 'inputs', 'stdin', 'stdout', 'outputs', 'sweeps', *SECTIONS}


def _word(value, kinds=(STRING,)):
    if isinstance(value, Late):
        return value.type in (*kinds, UNKNOWN)
    return isinstance(value, str) or (SCALAR in kinds and type(value) in (int, float))


def _source(entry):
    return entry['source'] if isinstance(entry, dict) else entry


def executable(program):
    """Resolve a command without launching it. Retain the selected wrapper or virtual environment."""
    found = shutil.which(text(program))
    if found is None:
        raise Fault('APPLICATION_NOT_FOUND', f'the program {program!r} was not found on this machine', '/command/0')
    return os.path.abspath(found)


class Command(Adaptor):
    version = 'schemaxis.command/1'

    def skeleton(self):
        path = value({'type': 'string'})
        kind = {'type': ['string', 'object']}
        entry = record({'source': path, 'type': kind,
                        'changes': value({'anyOf': [{'const': True}, array(path)]})}, ['source'])
        output = record({'path': value(ref('text')), 'type': kind, 'value': value({'enum': ['text', 'json']}),
                         'times': value(array(value(ref('number'))))}, ['path', 'type'])
        return record({'command': array(value({'type': ['string', 'number']}), 1),
                       'inputs': {'type': 'object', 'additionalProperties': {'anyOf': [path, entry]}},
                       'outputs': {'type': 'object', 'additionalProperties': value(output)},
                       'stdin': path, 'stdout': path}, ['command'], title='Console command')

    def check(self, document, location):
        if set(document) - KEYS:
            raise Fault('INVALID_COMMAND', f'unexpected keys {sorted(set(document) - KEYS)}', location,
                        allowed=sorted(KEYS))
        command = document.get('command')
        if not isinstance(command, list) or not command:
            raise Fault('INVALID_COMMAND', 'command is a list: the program, then its arguments', location + '/command')
        for index, word in enumerate(command):
            if not _word(word, (STRING, SCALAR)):
                raise Fault('INVALID_COMMAND', 'each word of a command is text or a number',
                            f'{location}/command/{index}')
        inputs = document.get('inputs', {})
        if not isinstance(inputs, dict):
            raise Fault('INVALID_COMMAND', 'inputs maps a file name in the job folder to its source',
                        location + '/inputs')
        for name, entry in inputs.items():
            place = f'{location}/inputs/{name}'
            relative(name, place)
            if isinstance(entry, dict) and (set(entry) - {'source', 'type', 'changes'} or 'source' not in entry):
                raise Fault('INVALID_COMMAND', 'an input is a source, or a source with a type and what changes',
                            place)
            changes = entry.get('changes', []) if isinstance(entry, dict) else []
            if changes is not True and not (isinstance(changes, list) and all(isinstance(one, str) for one in changes)):
                raise Fault('INVALID_COMMAND', 'changes is true, or a list of file and folder names in the input',
                            place + '/changes')
            if not _word(_source(entry)):
                raise Fault('INVALID_COMMAND', 'the source of an input is a path or another stage\'s output', place)
        for key in ('stdin', 'stdout'):
            if key in document:
                if not _word(document[key]):
                    raise Fault('INVALID_COMMAND', f'{key} is a file name in the job folder', f'{location}/{key}')
                relative(document[key], f'{location}/{key}')

    def outputs(self, document, location):
        return declared(document.get('outputs', {}), location + '/outputs')

    def accepts(self, document, location):
        return [(f'{location}/inputs/{escape(name)}/source', entry['source'], entry['type'])
                for name, entry in document.get('inputs', {}).items() if isinstance(entry, dict) and 'type' in entry]

    def locate(self, document):
        program = document['command'][0]
        if isinstance(program, Late):
            return None
        return {'program': executable(program)}

    def locate_series(self, document, contexts):
        """Check each distinct program in a sweep unless it depends on a future output."""
        program = document['command'][0]
        if not isinstance(program, Late) or program.stages:
            return None
        names = dict.fromkeys(text(program.read(context)) for context in contexts)
        return {'programs': {name: executable(name) for name in names}}

    def files(self, document, base):
        return {name: os.path.join(base, _source(entry)) for name, entry in document.get('inputs', {}).items()}

    def command(self, document, folder, base):
        argv = [text(word) for word in document['command']]
        return {'argv': [shutil.which(argv[0]) or argv[0]] + argv[1:], 'links': self.files(document, base),
                'changes': {name: entry['changes'] for name, entry in document.get('inputs', {}).items()
                            if isinstance(entry, dict) and 'changes' in entry},
                'stdin': document.get('stdin'), 'stdout': document.get('stdout')}

    def checked_command(self, document, folder, base, selected):
        """Launch the same executable that passed readiness even if PATH has changed."""
        spec = self.command(document, folder, base)
        if 'programs' in selected:
            spec['argv'][0] = selected['programs'][text(document['command'][0])]
        else:
            spec['argv'][0] = selected['program']
        return spec
