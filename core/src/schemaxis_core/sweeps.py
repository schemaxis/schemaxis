# Copyright (C) 2026 David L. F. Gaden.
"""Layer 1, sweeps: turning one written value into a series, and numbering the states.

A sweep is one digit of the state number. Sweeps that share a `sync` name in
the same place are one digit with several members. The first sweep is the
fastest digit.
"""
import copy
import math

from .expr.values import finite
from .faults import Fault


def _linear(spec, location):
    count, start, end = spec.get('count'), spec.get('start'), spec.get('end')
    if type(count) is not int or count < 1:
        raise Fault('INVALID_ANALYTIC', 'count must be a positive integer', location)

    def between(a, b, fraction):
        if isinstance(a, list) and isinstance(b, list) and len(a) == len(b) and a:
            return [between(x, y, fraction) for x, y in zip(a, b)]
        if type(a) not in (int, float) or type(b) not in (int, float) or not (finite(a) and finite(b)):
            raise Fault('INVALID_ANALYTIC', 'linear needs finite numbers or lists of equal length', location)
        return (1 - fraction) * a + fraction * b

    if count == 1 and start != end:
        raise Fault('INVALID_ANALYTIC', 'one value needs equal start and end', location)
    return [between(start, end, i / (count - 1) if count > 1 else 0) for i in range(count)]


def _values(spec, location):
    values = spec.get('values')
    if not isinstance(values, list) or not values:
        raise Fault('INVALID_ANALYTIC', 'values must be a list with at least one entry', location)
    return copy.deepcopy(values)


# An adaptor may add its own kinds of series here (a camera orbit, for example).
SERIES = {'values': (_values, {'values'}), 'linear': (_linear, {'start', 'end', 'count'})}


def generate(spec, location):
    """The list of values an `$analytic` definition stands for."""
    if not isinstance(spec, dict) or not isinstance(spec.get('type'), str) or spec['type'] not in SERIES:
        raise Fault('UNKNOWN_ANALYTIC', 'unknown kind of series', location, available=sorted(SERIES))
    make, keys = SERIES[spec['type']]
    extra = set(spec) - keys - {'type', 'sync'}
    if extra:
        raise Fault('INVALID_ANALYTIC', f'unexpected keys {sorted(extra)}', location, allowed=sorted(keys | {'type', 'sync'}))
    return make(spec, location)


class Sweeps:
    """Every sweep of one workflow, in the order of their digits."""

    def __init__(self, limit):
        self.limit = limit
        self.lengths = {}
        self.late = set()       # the sweeps whose length is not known yet

    def check_length(self, length, location):
        """Reject a sweep beyond the workflow limit before expanding it where possible."""
        if length > self.limit:
            raise Fault('EXPANSION_TOO_LARGE', f'a sweep of {length} values exceeds maxStates', location,
                        maxStates=self.limit)

    def add(self, identity, length, location):
        """Register a sweep, or a further member of a synchronised one."""
        self.check_length(length, location)
        known = self.lengths.setdefault(identity, length)
        if known != length:
            raise Fault('SWEEP_LENGTH_MISMATCH', f'sweeps that step together need equal lengths: {known} and {length}',
                        location, sweep=identity)
        return identity

    def analytic(self, owner, pointer, spec):
        """Register an `$analytic` written at `pointer`; returns its sweep and its values."""
        if isinstance(spec, dict) and spec.get('type') == 'linear' and type(spec.get('count')) is int:
            self.check_length(spec['count'], pointer)
        values = generate(spec, pointer)
        sync = spec.get('sync')
        if sync is not None and (not isinstance(sync, str) or not sync):
            raise Fault('INVALID_SYNC', 'sync must be a non-empty string', pointer)
        identity = f'{owner}sync:{sync}' if sync else pointer
        return self.add(identity, len(values), pointer), values

    def used(self, identities):
        """The sweeps that some stage reads, fastest digit first."""
        return [identity for identity in self.lengths if identity in identities]

    def count(self, order):
        total = math.prod(self.lengths[identity] for identity in order)
        if total > self.limit:
            raise Fault('EXPANSION_TOO_LARGE', f'{total} states exceed maxStates', '/maxStates', states=total,
                        maxStates=self.limit)
        return total

    def position(self, order, state):
        """Where each sweep stands at one state number."""
        position = {}
        for identity in order:
            position[identity] = state % self.lengths[identity]
            state //= self.lengths[identity]
        return position
