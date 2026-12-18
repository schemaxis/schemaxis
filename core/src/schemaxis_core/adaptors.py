# Copyright (C) 2026 David L. F. Gaden.
"""What an adaptor provides to the core, and how the core finds the adaptors installed.

An adaptor is an application's Schemaxis vocabulary and the code that carries
it out. The core reads only the markers, the declared inputs and the declared
outputs of a document; everything else in a document is the adaptor's business.
"""
from copy import deepcopy
from importlib import metadata
import hashlib
import os
import posixpath

from .expr.values import BOOLEAN, BOX, JSON, SCALAR, STRING, VECTOR
from .faults import Fault
from .lookup import Late

GROUP = 'schemaxis.adaptors'
VALUE_TYPES = (SCALAR, VECTOR, BOX, BOOLEAN, STRING, JSON)
_registered = {}


def leaves(path):
    """Every file and empty folder in a tree, with a flag for an empty folder."""
    for folder, folders, names in os.walk(path):
        folders.sort()
        if not folders and not names:
            yield folder, True
        for name in sorted(names):
            yield os.path.join(folder, name), False


def file_digest(path, known=None):
    """Content of a file or tree, including the relative names of empty folders. `known`
    keeps the content of each file read, by where it is stored, its size and its time of
    change, so that a file with several names is read once."""
    sha = hashlib.sha256()
    if os.path.isdir(path):
        for full, empty in leaves(path):
            name = os.path.relpath(full, path).encode() + b'\0'
            sha.update(b'\0' + name if empty else name + file_digest(full, known).encode())
        return sha.hexdigest()
    status = os.stat(path)
    stored = (status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns)
    if known is not None and stored in known:
        return known[stored]
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            sha.update(block)
    if known is not None:
        known[stored] = sha.hexdigest()
    return sha.hexdigest()


class Adaptor:
    """The contract. A document handed to these methods is resolved: constants, and a Late
    wherever a value depends on a sweep or on an earlier stage. `command` and `files`
    receive the document of one job, with every value in place.

    Layer 2 has two forms. An adaptor for a kept-open application names `inside`, the
    file that runs in the application's own Python and holds `apply(document, folder,
    inputs)`; `locate` then gives that Python as `program`, started with `flags`. Any
    other adaptor gives a `command` line and runs one process per job."""

    version = None      # the document version this adaptor handles
    inside = None       # the file that runs inside the application, if it is kept open
    flags = ()          # what the application's Python is started with, before the loop
    variations = ()     # in words: how two results of the same job may differ (guarantee 1)

    def operations(self):
        """Layer 3: read-only operation declarations with placement in a document (design 5.3).
        An adaptor without individually named operations returns none."""
        return ()

    def skeleton(self):
        """Layer 3: application-specific fields for authoring, before the core adds the version,
        variables and sweeps. An adaptor without a skeleton still checks and runs documents."""
        return None

    def live_nodes(self, document, location):
        """Node ids available for explicit inspection of an authored document, in order."""
        raise Fault('LIVE_DATA_UNSUPPORTED', 'this adaptor does not provide live bounds', location)

    def inspect_reader(self, document, location, node, read, base, time):
        """Read stored times and one sample's field declarations directly from disk.
        Resolve only the reader settings needed for inspection with read(pointer)."""
        raise Fault('LIVE_DATA_UNSUPPORTED', 'this adaptor does not inspect stored data', location)

    def bounds_document(self, document, location, node, read):
        """Resolve just the requested pipeline with read(pointer). The inside file's
        bounds(document, inputs, node) returns the box, selected time and newly made ids."""
        raise Fault('LIVE_DATA_UNSUPPORTED', 'this adaptor does not provide live bounds', location)

    def same(self, name, first, second):
        """Guarantee 1: whether two files are the same result for the output `name`.
        An adaptor whose application varies a result gives its own comparison here
        and says so in `variations`."""
        return file_digest(first) == file_digest(second)

    def check(self, document, location):
        """Layer 3: raise a Fault if the document is not valid. The application is not started."""

    def outputs(self, document, location):
        """Layer 3: the outputs this document will produce, by name (see `declared`)."""
        return {}

    def shared_outputs(self, document):
        """Layer 2: a key and names of outputs unchanged for that key and the same
        inputs within a stage. An opting-in worker skips names passed as `reused`."""
        return None, []

    def selections(self, document, location, facts):
        """Layer 1: (place, name, values) for every place in the document that stands for
        several values, each a job of its own: a sweep inside the stage, named `name` in what
        it produces. `facts(stage, output)` is what an earlier stage declares of an output.
        Values of None are not known until the stage's inputs exist (`selected`)."""
        return []

    def selected(self, document, base, location):
        """Layer 2: by place, the values of each selection that `selections` could not give,
        now that the inputs of this document exist."""
        return {}

    def accepts(self, document, location):
        """Layer 3: (location, value, type) for every place that takes another stage's output."""
        return []

    def representations(self, document, name):
        """Equivalent encodings this producer can write for one output, by output name and type."""
        return {}

    def with_outputs(self, document, names):
        """Return the document that writes the requested representations in order."""
        raise NotImplementedError

    def levels(self, document, location):
        """Layer 2, policy 6: (value, level) for the parts of a document that cost differently
        to change in the open application. Level 0 is the costliest, and a sweep that lands
        there changes least often. A part that is not listed counts as level 0."""
        return []

    def locate(self, document):
        """Readiness: where the application is on this machine, or raise a Fault."""
        return None

    def readiness(self, document, cache):
        """Check the site installation. Cache only facts shared within this request.
        A licence status is available, unavailable, not-required or unknown."""
        return self.locate(document)

    def files(self, document, base):
        """Layer 2: the files outside the run that this job reads, by label."""
        return {}

    def command(self, document, folder, base):
        """Layer 2: how to run this job as one process: argv, links, stdin, stdout."""
        raise NotImplementedError


def register(adaptor):
    """Make an adaptor available without installing a package (tests, notebooks)."""
    _registered[adaptor.version] = adaptor


def installed():
    """Every adaptor available: the console command, registered ones and installed packages."""
    from .command import Command
    found = {Command.version: Command()}
    for entry in metadata.entry_points(group=GROUP):
        if ':' not in entry.value:
            # Package entries describe Studio manifests. Scheduler entries name an object.
            continue
        adaptor = entry.load()
        adaptor = adaptor() if isinstance(adaptor, type) else adaptor
        found[adaptor.version] = adaptor
    found.update(_registered)
    return found


def operations(query='', *, adaptor=None, kind=None, document_version=None):
    """Layer 3: copies of installed operation declarations, in declaration order within a rank.
    Match every word, ignoring case. Look in options only if no operation matches directly."""
    words = query.casefold().split()
    exact, matches, options = [], [], []
    for version, provider in installed().items():
        if document_version not in (None, version) or not hasattr(provider, 'operations'):
            continue
        for row in provider.operations():
            if adaptor not in (None, row['adaptor']) or kind not in (None, row['kind']):
                continue
            row = {**row, 'documentVersion': version}
            name, definition = row['name'], row['definition']
            native = definition.get('native', '')
            terms = ' '.join([name, native, definition['meaning'], *definition['search']]).casefold()
            if words and ' '.join(words) in (name.casefold(), native.casefold()):
                exact.append(row)
            elif all(word in terms for word in words):
                matches.append(row)
            else:
                fields = ' '.join(term for key, spec in definition.get('options', {}).items()
                                  for term in (key, spec['meaning'], *spec.get('search', []))).casefold()
                if all(word in terms or word in fields for word in words):
                    options.append(row)
    return deepcopy(exact + matches or options)


def relative(path, location):
    """A path that stays inside a job's folder."""
    if isinstance(path, Late):
        return path
    clean = posixpath.normpath(path) if isinstance(path, str) and path else '..'
    if clean.startswith(('/', '..')) or clean == '.':
        raise Fault('INVALID_PATH', f'{path!r} is not a path inside the job folder', location)
    return clean


def declared(outputs, location):
    """Check a mapping of output declarations: each has a path and a type, and may be a value.
    `times` beside the type is a fact about an output before it exists: the times it will hold."""
    if not isinstance(outputs, dict):
        raise Fault('INVALID_OUTPUT', 'outputs maps a name to a path and a type', location)
    for name, output in outputs.items():
        place = f'{location}/{name}'
        if not isinstance(output, dict) or set(output) - {'path', 'type', 'value', 'times'} or 'path' not in output:
            raise Fault('INVALID_OUTPUT', 'an output has a path, a type and optionally value or times', place)
        if not all(type(time) in (int, float) for time in output.get('times', [])):
            raise Fault('INVALID_OUTPUT', 'times is a list of numbers', place + '/times')
        relative(output['path'], place)
        kind = output.get('type')
        if not kind or not isinstance(kind, (str, dict)):
            raise Fault('INVALID_OUTPUT', 'an output needs a type', place)
        if 'value' in output and (output['value'] not in ('json', 'text') or kind not in VALUE_TYPES):
            raise Fault('INVALID_OUTPUT', 'value is "json" or "text", and then the type is one of '
                        + ', '.join(VALUE_TYPES), place)
    return outputs


def parts(kind):
    return {'meaning': kind} if isinstance(kind, str) else kind


def fits(produced, accepted):
    """Whether data of one type can be handed to a place that accepts another.

    A type has up to three parts: what the data means, how it is laid out and
    how it is encoded. Parts that both sides state must agree.
    """
    produced, accepted = parts(produced), parts(accepted)
    return all(produced[part] == accepted[part] for part in produced.keys() & accepted.keys())
