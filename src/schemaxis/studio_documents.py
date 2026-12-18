# Copyright (C) 2026 David L. F. Gaden.
"""Revision-checked Studio document lifecycle, independent of HTTP transport."""
import copy
import uuid

from . import authoring
from .console_session import CONSOLE_TYPES
from .document_triage import classify
from .errors import fail, keys


def open_file(app, request):
    """Open a classified input or return a passive manifest/values view."""
    session = app.session
    result, source = classify(request.get('file'), request.get('provider'))
    provider, path = result['provider'], result['file']
    read_only = request.get('readOnly', False)
    if type(read_only) is not bool:
        fail('INVALID_REQUEST', 'Choose whether to open read-only', 'readOnly')
    if not provider or (provider == 'workflow' and read_only):
        return {**result, 'view': 'file-inspection', 'source': source}
    for identity, record in session._state['documents'].items():
        if record.get('file') == path:
            if not read_only:
                app.focus(identity)
            return {**app.document(identity), 'view': result['view']}
    session.new(result['name'], provider)
    session.open(path, classified_source=source)
    return {**app.document(session.active_document), 'view': result['view']}


def document_request(app, request):
    keys(request, ('action', 'id', 'name', 'provider', 'document', 'revision', 'source', 'format', 'file', 'readOnly'), 'documents')
    session = app.session
    action = request.get('action')
    if action == 'inspect-file':
        result, source = classify(request.get('file'))
        if result['view'] != 'file-inspection' and result['kind'] != 'workflow-input':
            fail('INVALID_REQUEST', 'Open this input in its adaptor or design window', result['file'])
        return {**result, 'view': 'file-inspection', 'source': source}
    with app.job_lock:
        if app.busy:
            fail('SESSION_BUSY', 'wait for the current native operation to finish')
        with app.lock:
            if action == 'new':
                provider = request.get('provider')
                if provider not in CONSOLE_TYPES:
                    fail('UNKNOWN_PROVIDER', 'choose a registered adaptor or workflow type', 'provider',
                         providers=sorted(CONSOLE_TYPES))
                initial = request.get('document')
                source = request.get('source')
                # Validate before creating, so a failed request leaves no orphan document.
                if source is not None:
                    authoring.analyse(source, lambda value: session._validate(value, provider), request.get("format", "json"))
                elif initial is not None:
                    session._validate(initial, provider)
                session.new(request.get('name') or provider.title(), provider)
                if source is not None:
                    session.edit_source(source, session.active_document, session._record['revision'], request.get('format', 'json'))
                elif initial is not None:
                    session._edit(initial)
            elif action == 'open':
                result = open_file(app, request)
                app.refresh_snapshot()
                return result
            elif action == 'activate':
                app.focus(request.get('id'))
            elif action in ('rename', 'duplicate', 'close'):
                identity = request.get('id')
                if identity not in session._state['documents']:
                    fail('UNKNOWN_DOCUMENT', 'document is not in this workspace', 'id')
                record = session._state['documents'][identity]
                authoring.check(record, identity, identity, request.get('revision'))
                root = session._history_root(session._state['nextRevision'] + 1) if action == 'duplicate' else None
                state = copy.deepcopy(session._state)
                if action == 'close':
                    if len(state['documents']) == 1:
                        fail('LAST_DOCUMENT', 'create another document before closing the last one')
                    # Close only this document's native client; do not delete files or run evidence.
                    runtime = session._runtimes.get(identity, {})
                    if runtime.get('client'):
                        runtime['client'].close()
                    session._runtimes.pop(identity, None)
                    del state['documents'][identity]
                    if state['activeDocument'] == identity:
                        state['activeDocument'] = next(iter(state['documents']))
                else:
                    name = request.get('name') or (record['name'] + ' copy' if action == 'duplicate' else '')
                    if not isinstance(name, str) or not name.strip():
                        fail('INVALID_DOCUMENT', 'provide a document name', 'name')
                    state['nextRevision'] += 1
                    if action == 'duplicate':
                        identity = str(uuid.uuid4())
                        state['documents'][identity] = copy.deepcopy(record)
                        state['documents'][identity].update(file=None, undo=[], redo=[], checkpoints=[], attempts=[], **root)
                        for key in ('identityTransition', 'archivedIdentityTransition', 'retiredVertices', 'historyIdentity'):
                            state['documents'][identity].pop(key, None)
                        state['activeDocument'] = identity
                    state['documents'][identity].update(name=name.strip(), revision=state['nextRevision'])
                session._commit(state)
                app.refresh_snapshot()
                if action == 'close':
                    return {'closed': identity, 'activeDocument': session.active_document}
                return app.document(identity)
            else:
                fail('INVALID_REQUEST', 'choose new, open, activate, rename, duplicate or close', 'action')
            app.refresh_snapshot()
            return app.document(session.active_document)
