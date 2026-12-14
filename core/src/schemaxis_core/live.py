# Copyright (C) 2026 David L. F. Gaden.
"""Explicit inspection of a reader on disk, or bounds in a separate application."""
from functools import partial
import os
import threading

from .adaptors import file_digest, installed
from .faults import Fault
from .lookup import Context, lates, realise
from .planning import Plan, checked_lookup
from .workers import Worker, WorkerFailure


def target(lookup, stage, feature):
    """The adaptor, authored document and pointer for one stage id."""
    location = lookup.pointer_of(lookup.index_of(stage, None, '/stages'))
    document = lookup.raw(location)
    adaptor = lookup.adaptors[document['version']]
    if not hasattr(adaptor, feature):
        raise Fault('LIVE_DATA_UNSUPPORTED', 'this adaptor does not provide this inspection', location)
    return adaptor, document, location


def read_at(lookup, context, pointer):
    """Read the selected state without attempting to produce earlier outputs."""
    value = lookup.at(pointer)
    for late in lates(value):
        if late.stages:
            raise Fault('LIVE_DATA_PENDING', 'this node needs a prior output', pointer,
                        stages=sorted(late.stages))
        if late.sweeps - context.position.keys():
            raise Fault('LIVE_DATA_PENDING', 'choose a workflow state', pointer)
    return realise(value, context)


def request(template, stage, parameters, state, base, feature):
    """Resolve a state when requested, otherwise read only the values the adaptor asks for."""
    if state is None:
        lookup = checked_lookup(template, parameters, installed())
        context = Context({})
    else:
        plan = Plan(template, parameters)
        if plan.problems:
            raise plan.problems[0]
        if plan.pending:
            raise Fault('LIVE_DATA_PENDING', 'the workflow is waiting for a sweep length', '/stages')
        if type(state) is not int or not 0 <= state < plan.states:
            raise Fault('INVALID_STATE', 'choose an existing workflow state', states=plan.states)
        lookup, context = plan.lookup, Context(plan.position(state))
    adaptor, document, location = target(lookup, stage, feature)
    base = os.path.abspath(base or os.curdir)
    if not os.path.isdir(base):
        raise Fault('INPUT_MISSING', 'the input folder does not exist', location, base=base)
    return adaptor, document, location, partial(read_at, lookup, context), base


class LiveData:
    """One serial, reusable worker. Only bounds starts it. Release or exit to free it."""

    def __init__(self):
        self._lock = threading.Lock()
        self._turn = threading.Lock()  # serialises worker I/O until the next release
        self._worker = self._key = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()

    @property
    def memory_bytes(self):
        """Resident bytes at the last successful request, zero after release."""
        worker = self._worker
        return worker.memory if worker else 0

    def release(self):
        """Interrupt this activation's bounds requests and free its worker. A later call may start afresh."""
        self._retire(permanent=False)

    def close(self):
        """Interrupt this activation and permanently close it to bounds requests."""
        self._retire(permanent=True)

    def _retire(self, permanent):
        """Detach the current worker, interrupt its I/O, then reap it after its caller unwinds."""
        with self._lock:
            turn, worker = self._turn, self._worker
            if turn is None:
                return
            self._turn = None if permanent else threading.Lock()
            self._worker = self._key = None
            if worker and turn.locked():
                worker.interrupt()
        if worker:
            with turn:
                worker.close()

    def _current(self, turn):
        """A retired request may neither start a worker nor return a stale measurement."""
        if turn is None or self._turn is not turn:
            raise Fault('LIVE_DATA_CANCELLED', 'this live bounds request was released')

    def _close(self):
        if self._worker:
            self._worker.close()
            self._worker = self._key = None

    def nodes(self, template, stage, *, parameters=None):
        """List node ids in document order, without launching the application."""
        adaptor, document, location = target(checked_lookup(template, parameters, installed()), stage, 'live_nodes')
        return list(adaptor.live_nodes(document, location))

    def inspect(self, template, stage, node, *, parameters=None, state=None, base=None, time=None):
        """Inspect a reader's stored times and one exact sample without using the live worker."""
        adaptor, document, location, read, base = request(template, stage, parameters, state, base, 'inspect_reader')
        try:
            result = adaptor.inspect_reader(document, location, node, read, base, time)
        except (OSError, ValueError) as problem:
            raise Fault('INPUT_MISSING', str(problem), location) from None
        return {**result, 'stage': stage, 'node': node, 'state': state}

    def bounds(self, template, stage, node, *, parameters=None, state=None, base=None):
        """Inspect a node at the document's time. Pass a zero-based plan state for sweeps.
        Every call rechecks input contents relative to base. Prior jobs are never run.
        The returned time is the pipeline request, which may lie between stored samples."""
        with self._lock:
            turn = self._turn
            self._current(turn)
        adaptor, authored, location, read, base = request(
            template, stage, parameters, state, base, 'bounds_document')
        document = adaptor.bounds_document(authored, location, node, read)
        adaptor.check(document, location)
        try:
            known = {}
            inputs = {path: file_digest(path, known) for path in adaptor.files(document, base).values()}
        except (OSError, ValueError) as problem:
            raise Fault('INPUT_MISSING', str(problem), location) from None
        paths = tuple(adaptor.candidates()) if hasattr(adaptor, 'candidates') else (adaptor.locate(document)['program'],)
        key = (paths, tuple(adaptor.flags), adaptor.inside, stage, base)
        with turn:
            try:
                with self._lock:
                    self._current(turn)
                    fresh = key != self._key
                if fresh:
                    program = adaptor.readiness(document, {})['program'] if hasattr(adaptor, 'candidates') else paths[0]
                with self._lock:
                    self._current(turn)
                    if fresh:
                        self._close()
                        self._worker = Worker([program, *adaptor.flags], adaptor.inside, os.devnull, interruptible=True)
                        self._key = key
                    worker = self._worker
                if fresh:
                    worker.ready()
                result = worker.bounds(document, node, inputs, base)
            except WorkerFailure as problem:
                with self._lock:
                    self._current(turn)
                    self._close()
                raise Fault('LIVE_DATA_FAILED', str(problem), location) from None
            with self._lock:
                self._current(turn)
                return {**result, 'stage': stage, 'node': node, 'state': state, 'memoryBytes': worker.memory}
