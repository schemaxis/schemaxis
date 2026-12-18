# Copyright (C) 2026 David L. F. Gaden.
"""Loopback server for Schemaxis Studio.

Security is inherited from the console server: loopback binding, a per-launch
token, Host and Origin checks, a strict content security policy and a one-MiB
request limit. Studio adds per-document reads, adaptor/schema/capability
discovery and role-scoped settings. Native work still runs one job at a time.
"""
import copy
import functools
import hashlib
import json
from pathlib import Path
import signal
import threading
import tempfile
import uuid
from urllib.parse import parse_qs, urlsplit

from . import authoring
from .adaptors import registry
from .console_server import ConsoleApplication, ConsoleHTTPServer, Handler as ConsoleHandler, fault
from .console_session import CONSOLE_TYPES
from .core.faults import SchemaxisError
from .errors import fail, keys
from .studio_settings import SettingsStore
from .studio_documents import document_request
from .studio_files import read_artifact, browse_inputs, choose_input_file
from .studio_cases import StudioCases
from .studio_setup import StudioSetup
from .studio_library import load_library
from .studio_results import StudioResults
from schemaxis_viewer.transport import ViewerTransport
from schemaxis_viewer.library import browse
from schemaxis_viewer import WEB_ROOT as VIEWER_ROOT

STATIC_ROOT = Path(__file__).with_name('studio_ui')
STATIC_TYPES = {'.html': 'text/html', '.mjs': 'text/javascript', '.js': 'text/javascript',
                '.css': 'text/css', '.svg': 'image/svg+xml', '.json': 'application/json',
                '.png': 'image/png'}


class StudioApplication(ConsoleApplication):
    def __init__(self, session):
        super().__init__(session)
        self.job_lock = threading.RLock()
        self.settings = SettingsStore(session.workspace)
        self.cases = StudioCases(self)
        self.setup = StudioSetup(self)
        self.results = StudioResults(self)
        self._schemas = {}
        self._catalogue = None
        self.startup = None
        self._snapshot = None
        self._snapshot_lock = threading.Lock()
        self.refresh_snapshot()

    # State ---------------------------------------------------------------

    def refresh_snapshot(self):
        """Publish a light, body-free summary. Callers hold the session lock."""
        state = self.session._state
        documents = []
        for identity, record in state['documents'].items():
            document = record['document'] if isinstance(record['document'], dict) else {}
            documents.append({
                'id': identity, 'name': record['name'], 'provider': record['provider'],
                'version': document.get('version'), 'revision': record['revision'],
                'valid': not record.get('diagnostics'), 'file': record.get('file'),
                'undoCount': len(record['undo']), 'redoCount': len(record['redo']),
            })
        configured = sorted(item['provider'] for item in self.setup.read()['applications'] if item['available'])
        with self._snapshot_lock:
            self._snapshot = {'activeDocument': state['activeDocument'], 'revision': state['nextRevision'],
                              'documents': documents, 'configured': configured}

    def light_state(self):
        # Never wait for a native job: return the last published summary instead.
        if self.lock.acquire(blocking=False):
            try:
                self.refresh_snapshot()
            finally:
                self.lock.release()
        with self._snapshot_lock:
            snapshot = copy.deepcopy(self._snapshot)
        with self.job_lock:
            jobs = [{'id': identity, 'status': job['status'], 'label': job.get('label'),
                     **({'message': job['fault']['message']} if (job.get('fault') or {}).get('message') else {})}
                    for identity, job in list(self.jobs.items())[-20:]]
        return {**snapshot, 'liveData': self.session.live_data.status(), 'busy': self.busy, 'jobs': jobs, 'workspace': str(self.session.workspace)}

    def focus(self, identity):
        """Make an explicitly named document active. Callers hold the session lock."""
        if identity is None:
            return
        if not isinstance(identity, str) or identity not in self.session._state['documents']:
            fail('UNKNOWN_DOCUMENT', 'document is not in this workspace', 'document')
        if self.session.active_document != identity:
            self.session.activate(identity)
        self.setup.configure_default(self.session.provider)

    def document(self, identity):
        with self.lock:
            records = self.session._state['documents']
            if identity not in records:
                fail('UNKNOWN_DOCUMENT', 'document is not in this workspace', 'id')
            record = records[identity]
            source = authoring.text(record)
            artifacts = next((item['artifacts'] for item in reversed(record['checkpoints'])
                              if item['revision'] == record['revision'] and item.get('native')), [])
            return {'id': identity, 'name': record['name'], 'provider': record['provider'],
                    'artifacts': copy.deepcopy(artifacts),
                    'revision': record['revision'], 'source': source, 'sourceFormat': record.get('sourceFormat', 'json'),
                    'document': copy.deepcopy(record['document']),
                    'valid': not record.get('diagnostics'),
                    'diagnostics': copy.deepcopy(record.get('diagnostics', [])),
                    'undoCount': len(record['undo']), 'redoCount': len(record['redo']),
                    'file': record.get('file'),
                    'sourceDigest': hashlib.sha256(source.encode('utf-8')).hexdigest()}

    def documents(self, request):
        return document_request(self, request)

    def schedule_request(self, request):
        from .studio_schedules import request as schedule_request
        return schedule_request(self, request)

    def author(self, value):
        if value.get('action') == 'validate_source':
            return self.validate_source({key: value[key] for key in
                ('provider', 'source', 'format', 'document', 'revision', 'operation') if key in value})
        # Focusing and editing are one transaction. Another tab cannot change
        # the active document between the revision check and mutation.
        with self.job_lock:
            if self.busy:
                fail('SESSION_BUSY', 'wait for the current native operation to finish')
            with self.lock:
                self.focus(value.get('document'))
                try:
                    return super().author(value)
                finally:
                    self.refresh_snapshot()

    def command(self, line, document=None, revision=None, *, live_preview=False, batch=False):
        if not isinstance(line, str) or len(line) > 100000:
            fail('INVALID_COMMAND', 'command must be a string of at most 100000 characters')
        with self.job_lock:
            if self.busy:
                fail('SESSION_BUSY', 'wait for the current native operation to finish')
            with self.lock:
                self.focus(document)
                if document is not None or revision is not None:
                    self.session._check_revision(document, revision)
                document, revision = self.identity()
                self.refresh_snapshot()
            identity = uuid.uuid4().hex
            self.busy = True
            self.jobs[identity] = {'status': 'running', 'label': line.split()[0] if line.split() else 'Command'}
            self.cancellations[identity] = threading.Event()

        def execute():
            outcome = {'status': 'failed', 'fault': {'code': 'INTERRUPTED', 'message': 'Native command interrupted'}}
            try:
                with self.lock:
                    from .dispatch import allocation
                    self.focus(document)
                    self.session._check_revision(document, revision)
                    with allocation({}, self.cancellations[identity]):
                        if batch:
                            result = self.session.preview(batch=True)
                        elif live_preview:
                            result = self._preview_document()
                        else:
                            result = self.session.execute(line)
                    self.refresh_snapshot()
                outcome = {'status': 'succeeded', 'result': result}
            except Exception as error:
                outcome = {'status': 'failed', 'fault': fault(error)}
            finally:
                with self.job_lock:
                    self.jobs[identity] = {**self.jobs[identity], **outcome}
                    self.busy = False
        try:
            self.job_owner.submit(identity, execute, self.cancellations[identity])
        except Exception:
            with self.job_lock:
                self.busy = False
                self.jobs.pop(identity, None)
                self.cancellations.pop(identity, None)
            raise
        return {'job': identity, 'status': 'running'}

    def _preview_document(self):
        session = self.session
        session._validate(session.document, draft=False)
        capabilities = CONSOLE_TYPES[session.provider].get('consoleCapabilities', {})
        if capabilities.get('liveGeometry') and session.executable and not session._assembly():
            if session.live is None:
                resolve_location = session._hook('live_location')
                session.start_live(resolve_location(session) if resolve_location else session.executable)
        result = session.preview()
        return {**result, 'live': session.live is not None}

    def preview_request(self, request):
        keys(request, ('document', 'revision'), 'preview')
        return self.command('preview', request.get('document'), request.get('revision'), live_preview=True)

    def run_request(self, request):
        keys(request, ('document', 'revision'), 'run')
        return self.command('Run', request.get('document'), request.get('revision'), batch=True)

    def input_file_request(self, request):
        keys(request, ('path', 'extensions'), 'input-file')
        return choose_input_file(self, request.get('path', ''), request.get('extensions', []))

    def peek_input_request(self, request):
        keys(request, ('provider', 'input', 'node'), 'peek-input')
        provider, document, node = request.get('provider'), request.get('input'), request.get('node')
        meta = registry.metadata(provider)
        if not isinstance(document, dict) or document.get('version') not in meta['routes'] or not isinstance(node, str):
            fail('INVALID_REQUEST', 'Choose an input node to preview')
        if not meta.get('studioPeek'):
            fail('UNSUPPORTED_INSPECTION', 'This adaptor has no metadata-only preview; live data inspection may be available')
        try:
            return {'available': True, **registry.binding(meta['studioPeek'])(document, node)}
        except SchemaxisError as error:
            if error.fault.code not in ('UNAVAILABLE_METADATA', 'RESOURCE_NOT_FOUND', 'UNSUPPORTED_INSPECTION'):
                raise
            return {'available': False, 'scope': error.fault.message, 'code': error.fault.code}

    def inspect_input_request(self, request):
        keys(request, ('provider', 'input', 'node', 'port', 'prepare', 'geometry'), 'inspect-input')
        provider, document, node = request.get('provider'), request.get('input'), request.get('node')
        port, prepare = request.get('port', 0), request.get('prepare', False)
        if type(port) is not int or port < 0 or type(prepare) is not bool or type(request.get('geometry', False)) is not bool:
            fail('INVALID_REQUEST', 'Choose a valid output port and inspection mode')
        if not isinstance(document, dict) or not isinstance(node, str) or not node:
            fail('INVALID_REQUEST', 'Choose a pipeline input to inspect')
        meta = registry.metadata(provider)
        if document.get('version') not in meta['routes'] or not meta.get('studioInspect'):
            fail('UNSUPPORTED_INSPECTION', 'This adaptor does not provide interactive input choices yet')
        hook = registry.binding(meta['studioInspect'])
        with self.job_lock:
            if self.busy:
                fail('SESSION_BUSY', 'Wait for the current native operation to finish')
            executable = self.setup.location(provider)
            if not self.setup.available(provider, executable):
                fail('NATIVE_UNAVAILABLE', 'Configure this application in Setup before inspecting its input')
            identity = uuid.uuid4().hex
            self.busy = True
            self.jobs[identity] = {'status': 'running', 'label': 'Inspect ' + node}
            self.cancellations[identity] = threading.Event()

        def execute():
            outcome = {'status': 'failed', 'fault': {'code': 'INTERRUPTED', 'message': 'Input inspection interrupted'}}
            try:
                from .dispatch import allocation
                from .configuration import native_provider
                from .pipeline import digest
                with (allocation({}, self.cancellations[identity]), self.session.native_libraries(), native_provider(provider),
                      tempfile.TemporaryDirectory(prefix='studio-inspect-') as root):
                    result = hook(document, node, executable, Path(root) / 'session', port=port, prepare=prepare,
                                  **({'geometry': True} if request.get('geometry') else {}),
                                  **({'live_data': self.session.live_data} if not prepare and meta.get('extents', {}).get('inspect') else {}))
                outcome = {'status': 'succeeded', 'result': {**result, 'inputDigest': digest(document)}}
            except Exception as error:
                outcome = {'status': 'failed', 'fault': fault(error)}
            finally:
                with self.job_lock:
                    self.jobs[identity] = {**self.jobs[identity], **outcome}
                    self.busy = False
        try:
            self.job_owner.submit(identity, execute, self.cancellations[identity])
        except Exception:
            with self.job_lock:
                self.busy = False
                self.jobs.pop(identity, None)
                self.cancellations.pop(identity, None)
            raise
        return {'job': identity, 'status': 'running'}

    def resident_geometry(self, request):
        from .spatial_actions import Draft
        keys(request, ('input', 'operation', 'node', 'draft', 'sessionDocument', 'view', 'refresh'), 'live-data-geometry')
        draft = Draft(request)
        node = request.get('node')
        if not isinstance(node, str) or not node:
            fail('INVALID_REQUEST', 'Choose a resident node to display', 'node')
        refresh = request.get('refresh', False)
        if type(refresh) is not bool:
            fail('INVALID_REQUEST', 'Refresh must be a boolean', 'refresh')
        provider = draft.selected.scope.adaptor.name
        metadata = registry.metadata(provider)
        if not metadata.get('extents', {}).get('inspect'):
            fail('UNSUPPORTED_INSPECTION', 'This adaptor has no resident geometry viewer')
        executable = self.setup.location(provider) if refresh else None
        locations = {provider: [executable] if metadata.get('locationKind') == 'roots' else executable} if executable else None
        # Reserve the native job slot, without configuring or starting a worker.
        with self.job_lock:
            if self.busy:
                fail('SESSION_BUSY', 'Wait for the current native operation to finish')
            identity = uuid.uuid4().hex
            self.busy = True
            self.jobs[identity] = {'status': 'running', 'label': 'Display ' + node}
            self.cancellations[identity] = threading.Event()

        def execute():
            outcome = {'status': 'failed', 'fault': {'code': 'INTERRUPTED', 'message': 'Display interrupted'}}
            try:
                from .dispatch import allocation
                with allocation({}, self.cancellations[identity]):
                    result = self.session.live_data.inspect(request, node, geometry=True, resident_only=True,
                                                           refresh_resident=refresh, locations=locations)
                owner = result.get('owner') or {}
                frame = hashlib.sha256(f"{owner['nonce']}:{owner['generation']}".encode()).hexdigest() if owner else None
                outcome = {'status': 'succeeded', 'result': draft.response(
                    geometry=result.get('geometry'), geometryUnavailable=result.get('geometryUnavailable'), node=node,
                    observation=result.get('observation'), time=(owner.get('visit') or {}).get('time'), frame=frame)}
            except Exception as error:
                outcome = {'status': 'failed', 'fault': fault(error)}
            finally:
                with self.job_lock:
                    self.jobs[identity] = {**self.jobs[identity], **outcome}
                    self.busy = False

        try:
            self.job_owner.submit(identity, execute, self.cancellations[identity])
        except Exception:
            with self.job_lock:
                self.busy = False
                self.jobs.pop(identity, None)
                self.cancellations.pop(identity, None)
            raise
        return {'job': identity, 'status': 'running'}

    def spatial_request(self, request):
        """Appendix A actions; spatial_load runs as a job with the busy and cancellation rules of inspection."""
        from .spatial_actions import Draft, run
        action = request.get('action')
        payload = {key: value for key, value in request.items() if key != 'action'}
        if action == 'live_data_status': return self.session.live_data.status()
        if action == 'live_data_geometry': return self.resident_geometry(payload)
        if action == 'live_data_list': return self.session.live_data.selection(payload)
        if action == 'live_data_unload':
            with self.job_lock:
                if self.busy: fail('SESSION_BUSY', 'Wait for loading or cancel it before disabling Live Data')
                return self.session.live_data.unload()
        if action == 'spatial_eval': return self.session.live_data.evaluate(payload)
        if action not in ('spatial_load', 'live_data_load', 'live_data_refresh'):
            return run(action, payload)
        adaptor = Draft(payload).selected.scope.adaptor
        if adaptor.extents is not True:
            fail('EXTENTS_UNSUPPORTED', 'this adaptor does not report extents, so there is nothing to load',
                 adaptor=adaptor.name)
        with self.job_lock:
            if self.busy:
                fail('SESSION_BUSY', 'Wait for the current native operation to finish')
            executable = self.setup.location(adaptor.name)
            if not self.setup.available(adaptor.name, executable):
                fail('NATIVE_UNAVAILABLE', 'Configure this application in Setup before loading extents')
            identity = uuid.uuid4().hex
            self.busy = True
            self.jobs[identity] = {'status': 'running', 'label': 'Refresh from Live Data' if action == 'live_data_refresh' else 'Enable Live Data'}
            self.cancellations[identity] = threading.Event()
        roots = registry.metadata(adaptor.name).get('locationKind') == 'roots'
        locations = {adaptor.name: [executable] if roots else executable}
        try:
            self.job_owner.submit(identity, functools.partial(self._load_extents, identity, payload, locations, refresh_only=action == 'live_data_refresh'),
                                  self.cancellations[identity])
        except Exception:
            with self.job_lock:
                self.busy = False
                self.jobs.pop(identity, None)
                self.cancellations.pop(identity, None)
            raise
        return {'job': identity, 'status': 'running'}

    def _load_extents(self, identity, payload, locations, *, refresh_only=False):
        outcome = {'status': 'failed', 'fault': {'code': 'INTERRUPTED', 'message': 'Loading extents interrupted'}}
        try:
            from .dispatch import allocation
            with allocation({}, self.cancellations[identity]), self.session.native_libraries():
                method = self.session.live_data.refresh if refresh_only else self.session.live_data.load
                outcome = {'status': 'succeeded', 'result': method(payload, locations=locations)}
        except Exception as error:
            outcome = {'status': 'failed', 'fault': fault(error)}
        finally:
            with self.job_lock:
                self.jobs[identity] = {**self.jobs[identity], **outcome}
                self.busy = False

    def design(self, request):
        keys(request, ('document', 'revision', 'action', 'params'), 'design')
        from .workflow_authoring import design_action
        params = request.get('params', {})
        if not isinstance(params, dict):
            fail('INVALID_REQUEST', 'params must be an object', 'params')
        with self.job_lock:
            if self.busy:
                fail('SESSION_BUSY', 'wait for the current native operation to finish')
            with self.lock:
                self.focus(request.get('document'))
                try:
                    return design_action(self.session, request.get('document'), request.get('revision'),
                                         request.get('action'), params)
                finally:
                    self.refresh_snapshot()

    def validate_source(self, value):
        from .studio_validation import CONTEXT_FIELDS, operation_validator
        keys(value, ('provider', 'source', 'format', *CONTEXT_FIELDS), 'validate')
        provider, source = value.get('provider'), value.get('source')
        if provider not in CONSOLE_TYPES:
            fail('UNKNOWN_PROVIDER', 'choose a registered adaptor or workflow type', 'provider')
        if not isinstance(source, str) or len(source.encode('utf-8')) > authoring.LIMIT:
            fail('INVALID_DOCUMENT', 'source must be text of at most one MiB', 'source')
        with self.lock:
            validation = None
            def check(candidate):
                nonlocal validation
                result = self.session._validate(candidate, provider)
                if isinstance(result, dict) and result.get('deferred'):
                    validation = result
                return result
            if any(key in value for key in CONTEXT_FIELDS):
                check, validation = operation_validator(self.session, value, provider)
            document, diagnostics = authoring.analyse(
                source, check, value.get('format', 'json'))
        return {'valid': not diagnostics, 'diagnostics': diagnostics,
                **({'validation': validation} if validation is not None else {})}

    # Discovery -----------------------------------------------------------

    def functions(self):
        """Typed, pure function declarations for the expression picker."""
        from .functions import FUNCTIONS
        return {'functions': FUNCTIONS.describe(), 'analytics': ['linear', 'values', 'orbit']}

    def adaptors(self):
        from .capabilities import CapabilityCatalogue
        discovery = CapabilityCatalogue()
        providers = {item['id']: item for item in registry.discover()['providers']}
        result = []
        for name, item in sorted(CONSOLE_TYPES.items()):
            meta = providers.get(name, {})
            studio = _studio_metadata(name)
            result.append({
                'id': name, 'version': item['version'],
                'routes': [item['version'], *meta.get('additionalDocumentVersions', [])],
                'hostOnly': bool(item.get('hostOnly')),
                'emptyDocument': copy.deepcopy(item.get('consoleTemplate',
                                                        {'version': item['version'], 'nodes': []})),
                'scope': meta.get('scope', ''), 'keywords': meta.get('keywords', []),
                'operations': meta.get('operations', []),
                'runtimeFamily': meta.get('runtimeFamily'),
                **({'display': copy.deepcopy(item['display'])} if isinstance(item.get('display'), dict) else {}),
                'console': copy.deepcopy(item.get('consoleCapabilities', {})),
                'execution': meta.get('executionCapabilities', {}),
                'viewers': studio.get('viewers', _default_viewers(item)),
                'templates': [{k: t[k] for k in ('id', 'title', 'description', 'fields') if k in t}
                              for t in studio.get('templates', [])],
                'snippetCount': len(studio.get('snippets', [])),
                'subsets': studio.get('subsets', []),
                **(discovery.application_projection(name) if name in registry.ADAPTORS else {}),
            })
        return {'adaptors': result}

    def studio_adaptor(self, name, version=None):
        if name not in CONSOLE_TYPES:
            fail('UNKNOWN_PROVIDER', 'choose a registered adaptor', 'id')
        studio = _studio_metadata(name)
        kinds = {}
        if name in registry.ADAPTORS and registry.metadata(name).get('declarations'):
            kinds = {key: spec['kinds'] for key, spec in registry.declarations(name).items() if spec.get('kinds')}
        from .studio_catalogue import catalogue
        additions = catalogue(name, version) if name in registry.ADAPTORS else {'items': [], 'definitions': {}}
        if version and name in registry.ADAPTORS and version != registry.metadata(name)['version']:
            templates = [item for item in studio.get('templates', [])
                         if item.get('document', {}).get('version') == version]
            studio = {**studio, 'snippets': [], 'templates': templates, 'categories': []}
        meta = registry.metadata(name) if name in registry.ADAPTORS else {}
        return {**studio, 'id': name, 'operationKinds': kinds, 'addCatalogue': additions,
                'inspection': {'metadata': bool(meta.get('studioPeek')), 'metadataOperations': meta.get('studioPeekOperations'), 'live': bool(meta.get('studioInspect')),
                               'geometry': bool(meta.get('studioInspectGeometry'))},
                'viewers': studio.get('viewers', _default_viewers(CONSOLE_TYPES[name]))}

    def schema(self, version, scope=None):
        if not isinstance(version, str):
            fail('INVALID_REQUEST', 'provide a document version', 'version')
        # A workflow operation's own document admits workflow-only references
        # (artifacts and captured inputs); standalone documents never do.
        if scope not in (None, 'workflow'):
            fail('INVALID_REQUEST', 'scope must be workflow or omitted', 'scope')
        key = version if scope is None else (version, scope)
        if key not in self._schemas:
            try:
                from .studio_guidance import SHARED, enrich_shared, enrich_markers, document_annotator
                from .schema_authoring import WORKFLOW_VERSIONS, version_schema
                if scope is not None and version not in WORKFLOW_VERSIONS:
                    fail('UNSUPPORTED_VERSION', 'this document version cannot be a workflow operation', 'version')
                if version in SHARED and scope is None:
                    schema = enrich_shared(version)
                else:
                    schema = enrich_markers(version_schema(version, authored=True, artifact=scope == 'workflow',
                                                           annotate=document_annotator(version)))
            except SchemaxisError as error:
                fail('UNKNOWN_VERSION', 'no authored schema is registered for this document version', 'version',
                     version=version, scope=scope, cause=error.fault.code)
            self._schemas[key] = json.dumps(schema, allow_nan=False, separators=(',', ':')).encode()
        return self._schemas[key]

    def capabilities(self, request):
        keys(request, ('action', 'query', 'scope', 'id', 'inputKind', 'outputKind', 'limit', 'cursor',
                       'pointer', 'sections'), 'capabilities')
        if self._catalogue is None:
            from .capabilities import CapabilityCatalogue
            self._catalogue = CapabilityCatalogue()
        catalogue, action = self._catalogue, request.get('action')
        page = {key: request[key] for key in ('limit', 'cursor') if key in request}
        if action == 'browse':
            return catalogue.browse(request.get('scope', 'root'), **page)
        if action == 'search':
            return catalogue.search(request.get('query', ''), scope=request.get('scope', 'root'),
                                    input_kind=request.get('inputKind'), output_kind=request.get('outputKind'), **page)
        if action == 'describe':
            return catalogue.describe(request.get('id'), sections=request.get('sections'))
        if action == 'schema':
            return catalogue.schema(request.get('id'), pointer=request.get('pointer', ''), **page)
        fail('INVALID_REQUEST', 'choose browse, search, describe or schema', 'action')

    def settings_request(self, request):
        keys(request, ('action', 'values', 'role'), 'settings')
        if request.get('action') == 'read':
            return self.settings.read()
        if request.get('action') == 'write':
            return self.settings.write(request.get('values'), request.get('role'))
        fail('INVALID_REQUEST', 'choose read or write', 'action')

    def case_request(self, request):
        return self.cases.request(request)

    def setup_request(self, request):
        return self.setup.request(request)


def _adaptor_directory(name):
    return Path(str(registry.adaptor_files(name)))


def _studio_metadata(name):
    return load_library(name)


def _default_viewers(item):
    console = item.get('consoleCapabilities', {})
    viewers = []
    if console.get('liveGeometry') or console.get('geometryReferences'):
        viewers.append('3d')
    if console.get('imagePixelReferences'):
        viewers.append('image')
    return viewers


class StudioHandler(ViewerTransport, ConsoleHandler):
    viewer_embedded = True

    def _viewer(self, parsed, *, head=False):
        self.authorised(parsed)
        route = parsed.path[len('/artifact-viewer/'):]
        query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        library = self.server.application.results.refresh()
        if route == 'api/library':
            return self.respond(json.dumps(library.listing()).encode(), 'application/json', head)
        if route == 'api/browse':
            return self.respond(json.dumps(browse(query.get('directory'))).encode(), 'application/json', head)
        if route == 'api/inventory':
            return self.respond(json.dumps(library.records(query['id'], '/artifact-viewer/api/')).encode(), 'application/json', head)
        if route == 'inventory.json':
            return self.respond(b'[]', 'application/json', head)
        if route.startswith('api/file/'):
            identity, index = route[len('api/file/'):].split('/')
            try:
                path = library.file(identity, index)
            except ValueError as error:
                return self.send(409, {'fault': {'code': 'STALE_ARTIFACT', 'message': str(error)}})
            return self.serve_file(path, head, artifact=True)
        return self.send(404, {'fault': {'code': 'NOT_FOUND', 'message': 'unknown viewer resource'}})

    def do_HEAD(self):
        parsed = urlsplit(self.path)
        if parsed.path.startswith('/artifact-viewer/api/file/'):
            try:
                return self._viewer(parsed, head=True)
            except Exception as error:
                return self.send(400, {'fault': fault(error)})
        return self.send(405, {'fault': {'code': 'METHOD_NOT_ALLOWED'}})

    def _static(self, parsed):
        viewer = parsed.path.startswith('/artifact-viewer/')
        relative = (parsed.path[len('/artifact-viewer/'):] or 'index.html') if viewer else ('index.html' if parsed.path in ('/', '') else parsed.path.lstrip('/'))
        root = VIEWER_ROOT.resolve() if viewer else STATIC_ROOT.resolve()
        path = (root / relative).resolve()
        if (root not in path.parents and path != root) or path.suffix not in STATIC_TYPES or not path.is_file():
            return self.send(404, {'fault': {'code': 'NOT_FOUND', 'message': 'unknown resource'}})
        if 'tests' in path.relative_to(root).parts:
            return self.send(404, {'fault': {'code': 'NOT_FOUND', 'message': 'unknown resource'}})
        content_type = STATIC_TYPES[path.suffix]
        if path.suffix == '.json':
            # Static JSON is already encoded; send() encodes application/json objects.
            content_type += '; charset=utf-8'
        if viewer:
            return self.respond(path.read_bytes(), content_type, False)
        return self.send(200, path.read_bytes(), content_type)

    def do_GET(self):
        try:
            parsed = urlsplit(self.path)
            if parsed.path.startswith('/artifact-viewer/api/') or parsed.path == '/artifact-viewer/inventory.json':
                return self._viewer(parsed)
            if not parsed.path.startswith('/api/'):
                return self._static(parsed)
            self.authorised(parsed)
            app = self.server.application
            query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
            if parsed.path == '/api/state':
                return self.send(200, app.light_state())
            if parsed.path.startswith('/api/jobs/'):
                return self.send(200, app.cases.snapshot(parsed.path.rsplit('/', 1)[1]))
            if parsed.path == '/api/startup':
                return self.send(200, app.startup)
            if parsed.path == '/api/document':
                return self.send(200, app.document(query.get('id')))
            if parsed.path == '/api/adaptors':
                return self.send(200, app.adaptors())
            if parsed.path == '/api/functions':
                return self.send(200, app.functions())
            if parsed.path == '/api/studio/adaptor':
                return self.send(200, app.studio_adaptor(query.get('id'), query.get('version')))
            if parsed.path == '/api/schema':
                # Pre-encoded and cached; a charset suffix bypasses re-encoding in send().
                return self.send(200, app.schema(query.get('version'), query.get('scope')), 'application/json; charset=utf-8')
            if parsed.path == '/api/input-files':
                return self.send(200, browse_inputs(app, query.get('directory'), query.get('extensions', '')))
            if parsed.path == '/api/file':
                data, content_type = read_artifact(app, query.get('path'), query.get('sha256'))
                return self.send(200, data, content_type)
            if parsed.path in ('/api/geometry', '/api/image', '/api/image-info'):
                with app.lock:
                    app.focus(query.get('document'))
                    if 'revision' in query:
                        app.session._check_revision(query.get('document'), int(query['revision']))
                    return super().do_GET()
            return super().do_GET()
        except Exception as error:
            denied = isinstance(error, SchemaxisError) and error.fault.code == 'ACCESS_DENIED'
            self.send(403 if denied else 400, {'fault': fault(error)})

    def do_POST(self):
        parsed = urlsplit(self.path)
        routes = {'/api/documents': 'documents', '/api/capabilities': 'capabilities', '/api/schedules': 'schedule_request',
                  '/api/settings': 'settings_request', '/api/validate': 'validate_source',
                  '/api/design': 'design', '/api/cases': 'case_request', '/api/setup': 'setup_request',
                  '/api/preview': 'preview_request', '/api/run': 'run_request', '/api/input-file': 'input_file_request',
                  '/api/inspect-input': 'inspect_input_request', '/api/peek-input': 'peek_input_request',
                  '/api/spatial': 'spatial_request'}
        if parsed.path == '/artifact-viewer/api/open':
            try:
                self.authorised(parsed)
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 65536:
                    fail('INVALID_REQUEST', 'provide a local folder path')
                value = json.loads(self.rfile.read(size))
                paths = value.get('paths')
                if not isinstance(paths, list) or not paths or len(paths) > 100 or not all(isinstance(path, str) for path in paths):
                    fail('INVALID_REQUEST', 'choose local files or folders')
                library = self.server.application.results.library
                identity = library.register(paths)
                return self.send(200, {'id': identity, 'records': library.records(identity, '/artifact-viewer/api/'), 'sources': library.sources(identity)})
            except Exception as error:
                denied = isinstance(error, SchemaxisError) and error.fault.code == 'ACCESS_DENIED'
                return self.send(403 if denied else 400, {'fault': fault(error)})
        if parsed.path not in routes:
            return super().do_POST()
        try:
            self.authorised(parsed)
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 1024 * 1024:
                fail('INVALID_REQUEST', 'request body must be between one byte and one MiB')
            value = json.loads(self.rfile.read(size))
            if not isinstance(value, dict):
                fail('INVALID_REQUEST', 'request body must be an object')
            return self.send(200, getattr(self.server.application, routes[parsed.path])(value))
        except Exception as error:
            denied = isinstance(error, SchemaxisError) and error.fault.code == 'ACCESS_DENIED'
            self.send(403 if denied else 400, {'fault': fault(error)})


class StudioHTTPServer(ConsoleHTTPServer):
    def __init__(self, application, port=0):
        super().__init__(application, port)
        self.RequestHandlerClass = StudioHandler


def serve(session, port=0, *, open_path=None, read_only=False, open_browser=False):
    application = StudioApplication(session)
    try:
        if open_path is not None:
            opened = application.documents({'action': 'open', 'file': str(open_path), 'readOnly': read_only
                                            or application.settings.read()['values']['role'] == 'user'})
            application.startup = {'file': opened['file'], 'view': opened['view'], 'document': opened.get('id') if opened['view'] != 'file-inspection' else None,
                                   'readOnly': read_only}
        server = StudioHTTPServer(application, port)
    except Exception:
        application.close()
        raise
    print('Schemaxis Studio: ' + server.url, flush=True)
    previous_term = None
    if threading.current_thread() is threading.main_thread():
        previous_term = signal.getsignal(signal.SIGTERM)

        def terminate(signum, frame):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, terminate)
    try:
        if open_browser:
            import webbrowser
            webbrowser.open(server.url)
        server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:
        pass
    finally:
        if previous_term is not None:
            signal.signal(signal.SIGTERM, previous_term)
        server.server_close()
        application.close()
    return {'status': 'closed', 'workspace': str(session.workspace)}
