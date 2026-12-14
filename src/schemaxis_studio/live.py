# Copyright (C) 2026 David L. F. Gaden.
"""Studio requests for stored reader facts and one explicitly owned bounds session."""
from datetime import datetime, timezone
from threading import Lock

from schemaxis_core import Fault, LiveData

from .files import chosen
from .workflow import parsed, workflow


class LiveBounds:
    """One current activation, with ordered requests from each Studio page."""

    def __init__(self):
        self._live = LiveData()
        self._owner = None
        self._latest = {}
        self._lock = Lock()
        self._closed = False

    def close(self):
        """End the session and prevent later requests from reopening it."""
        with self._lock:
            self._closed = True
            self._owner = None
            self._live.close()

    def _release(self):
        """Retire the activation, including bounds requests about to enter the core."""
        self._owner = None
        self._live.close()
        self._live = LiveData()

    def request(self, action, request):
        """Discover nodes, inspect stored files, or perform an owned bounds action."""
        try:
            if action == 'release':
                return self._owned(action, request)
            document, problem = parsed(request.get('text'))
            if problem:
                return {'problem': problem}
            template = workflow(document)
            stage = request.get('stage')
            if not isinstance(stage, str) or not stage:
                raise ValueError('choose a stage')
            if action == 'nodes':
                return {'nodes': self._live.nodes(template, stage, parameters=request.get('parameters'))}
            base = chosen(request.get('path')).parent
            node = request.get('node')
            if not isinstance(node, str) or not node:
                raise ValueError('choose a node')
            if action == 'inspect':
                result = self._live.inspect(template, stage, node, parameters=request.get('parameters'),
                                            state=request.get('state'), base=base, time=request.get('time'))
                return {'result': result}
            return self._owned(action, request, template, node, base)
        except Fault as problem:
            return {'problem': problem.to_dict()}

    def _owned(self, action, request, template=None, node=None, base=None):
        """Reject out-of-order actions before they can touch the native session."""
        page, owner, order = (request.get(key) for key in ('page', 'owner', 'order'))
        if not all(isinstance(value, str) and 0 < len(value) <= 64 for value in (page, owner)):
            raise ValueError('missing Live Data owner')
        if type(order) is not int or order < 1:
            raise ValueError('missing Live Data request order')
        owner = (page, owner)
        with self._lock:
            if self._closed or order <= self._latest.get(page, 0):
                raise Fault('LIVE_DATA_STALE', 'This Live Data request has been superseded.')
            self._latest[page] = order
            if action == 'release':
                if self._owner == owner:
                    self._release()
                return {}
            if self._owner != owner:
                if self._owner is not None:
                    self._release()
                self._owner = owner
            live = self._live
        result = live.bounds(template, request['stage'], node, parameters=request.get('parameters'),
                             state=request.get('state'), base=base)
        with self._lock:
            if self._closed or self._live is not live:
                raise Fault('LIVE_DATA_STALE', 'This Live Data request has been superseded.')
        return {'result': {**result, 'measuredAt': datetime.now(timezone.utc).isoformat()}}
