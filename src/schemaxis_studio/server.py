# Copyright (C) 2026 David L. F. Gaden.
"""Layer 4, Studio: the loopback server.

As the standalone viewer: bound to 127.0.0.1, every address under a token made for
this launch, the Host and Origin of each request checked. The standalone viewer's
Explorer is served from the same origin under `viewer/`, over the viewer's own
library and transport, so it can be framed beside the editor."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
from urllib.parse import parse_qs, urlsplit

from schemaxis_core import operations, schema
from schemaxis_viewer import WEB_ROOT as VIEWER_ROOT
from schemaxis_viewer.library import LocalLibrary, browse
from schemaxis_viewer.transport import ViewerTransport

from . import WEB_ROOT
from .files import MAX_TEXT, browse_inputs, read_text, write_text
from .live import LiveBounds
from .runs import Runs
from .workflow import checked, described_variables, planned

MAX_REQUEST = MAX_TEXT + 65536


class Studio:
    """What one launch of Studio holds: the viewer's library and the runs it started."""

    def __init__(self, startup=None):
        self.library = LocalLibrary()
        self.runs = Runs()
        self.live = LiveBounds()
        self.startup = str(Path(startup).resolve()) if startup else None

    def viewer(self, request):
        """The collection of one run folder, for the embedded Explorer."""
        folder = request.get('folder')
        if not isinstance(folder, str) or not Path(folder).is_dir():
            raise ValueError('choose a run folder')
        return {'id': self.library.register([folder], label=Path(folder).name)}

    def post(self, route, request):
        if route == 'open':
            return read_text(request.get('path'))
        if route == 'save':
            return write_text(request.get('path'), request.get('text'))
        if route in ('live/nodes', 'live/bounds', 'live/release', 'live/inspect'):
            return self.live.request(route.split('/')[-1], request)
        if route == 'check':
            return checked(request.get('text'), readiness=request.get('readiness') is not False)
        if route == 'plan':
            return planned(request.get('text'))
        if route == 'variables':
            return described_variables(request.get('text'))
        if route == 'operations':
            query, version = request.get('query', ''), request.get('documentVersion')
            if not isinstance(query, str) or (version is not None and not isinstance(version, str)):
                raise ValueError('query and documentVersion must be text when supplied')
            return operations(query, document_version=version)
        if route == 'schema':
            version = request.get('documentVersion')
            if not isinstance(version, str):
                raise ValueError('documentVersion must be text')
            return schema(version)
        if route == 'run':
            return self.runs.start(request.get('path'), request.get('parameters'))
        if route == 'runs':
            return self.runs.listing(request.get('paths') or [])
        if route == 'stop':
            return self.runs.stop(request.get('folder'))
        if route == 'viewer':
            return self.viewer(request)
        raise KeyError(route)


class StudioServer(ThreadingHTTPServer):
    """Close the server's live session on shutdown."""

    studio = None

    def server_close(self):
        try:
            super().server_close()
        finally:
            if self.studio is not None:
                self.studio.live.close()


def make_server(port=0, startup=None):
    studio = Studio(startup)
    token = secrets.token_urlsafe(24)
    prefix = '/' + token + '/'

    class Handler(ViewerTransport, BaseHTTPRequestHandler):
        viewer_embedded = True

        def log_message(self, format, *args):
            pass

        def authorised(self):
            if self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}':
                raise PermissionError('Invalid local host')
            origin = self.headers.get('Origin')
            if origin and origin != f'http://127.0.0.1:{self.server.server_port}':
                raise PermissionError('Cross-origin request denied')

        def answer(self, value):
            self.respond(json.dumps(value).encode(), 'application/json', False)

        def do_HEAD(self):
            self.do_GET(head=True)

        def do_GET(self, head=False):
            parsed = urlsplit(self.path)
            if not parsed.path.startswith(prefix):
                return self.send_error(404)
            route = parsed.path[len(prefix):]
            query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
            try:
                self.authorised()
                if route == 'api/startup':
                    return self.answer({'path': studio.startup})
                if route == 'api/input-files':
                    return self.answer(browse_inputs(query.get('directory'), query.get('extensions', '')))
                if route.startswith('viewer/api/'):
                    return self.viewer_api(route[len('viewer/api/'):], query, head)
                if route == 'viewer/inventory.json':
                    return self.respond(b'[]', 'application/json', head)
            except PermissionError:
                return self.send_error(403)
            except ValueError as error:
                return self.failure(409, str(error), 'STALE_COLLECTION')
            except (KeyError, IndexError, OSError):
                return self.send_error(404)
            root, name = (VIEWER_ROOT, route[len('viewer/'):]) if route.startswith('viewer/') else (WEB_ROOT, route)
            path = (root / (name or 'index.html')).resolve()
            if not path.is_relative_to(root.resolve()) or not path.is_file():
                return self.send_error(404)
            self.serve_file(path, head)

        def viewer_api(self, route, query, head):
            if route == 'library':
                return self.respond(json.dumps(studio.library.listing()).encode(), 'application/json', head)
            if route == 'browse':
                return self.respond(json.dumps(browse(query.get('directory'))).encode(), 'application/json', head)
            if route == 'inventory':
                records = studio.library.records(query['id'], prefix + 'viewer/api/')
                return self.respond(json.dumps(records).encode(), 'application/json', head)
            if route.startswith('file/'):
                identity, index = route[len('file/'):].split('/')
                return self.serve_file(studio.library.file(identity, index), head, artifact=True)
            raise KeyError(route)

        def do_POST(self):
            route = urlsplit(self.path).path
            try:
                self.authorised()
                if not route.startswith(prefix + 'api/') and route != prefix + 'viewer/api/open':
                    return self.send_error(404)
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= MAX_REQUEST:
                    return self.send_error(400)
                request = json.loads(self.rfile.read(size))
                if not isinstance(request, dict):
                    raise ValueError('send a JSON object')
                if route == prefix + 'viewer/api/open':
                    paths = request.get('paths')
                    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
                        raise ValueError('Choose a local folder')
                    identity = studio.library.register(paths)
                    return self.answer({'id': identity, 'records': studio.library.records(identity, prefix + 'viewer/api/'),
                                        'sources': studio.library.sources(identity)})
                return self.answer(studio.post(route[len(prefix + 'api/'):], request))
            except PermissionError:
                return self.send_error(403)
            except KeyError:
                return self.send_error(404)
            except (OSError, ValueError, TypeError) as error:
                return self.failure(400, str(error), 'STUDIO_REQUEST')

    server = StudioServer(('127.0.0.1', port), Handler)
    server.studio = studio
    server.url = f'http://127.0.0.1:{server.server_port}{prefix}'
    return server
