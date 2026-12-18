# Copyright (C) 2026 David L. F. Gaden.
"""Start Schemaxis Studio on this machine."""
import argparse
from importlib.util import find_spec
import json
import os
from pathlib import Path
import signal
import webbrowser


def end(signum, frame):
    """Handle termination through the same shutdown path as Ctrl+C."""
    raise KeyboardInterrupt


def preview_document(path):
    """Whether a regular JSON file declares a workflow or parameters for the preview."""
    from .files import MAX_TEXT
    if path is None or not path.is_file():
        return False
    try:
        with path.open('rb') as stream:
            data = stream.read(MAX_TEXT + 1)
        document = json.loads(data.decode('utf-8')) if len(data) <= MAX_TEXT else None
    except (OSError, ValueError, RecursionError):
        return False
    return isinstance(document, dict) and document.get('version') in ('schemaxis.workflow/2', 'schemaxis.parameters/1')


def default_workspace():
    """Persistent desktop workspace for a launch without an explicit workspace."""
    state = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local' / 'state')
    return state / 'schemaxis' / 'studio'


def run_desktop(parser, options):
    """Own the full Studio's workspace session until the server shuts down."""
    if find_spec('fcntl') is None:
        parser.error('full Studio requires POSIX fcntl workspace locking. Use --preview on this platform.')
    from schemaxis.console import AdaptorConsoleSession
    from schemaxis.core.faults import SchemaxisError
    from schemaxis.studio_server import serve

    workspace = options.workspace.expanduser() if options.workspace is not None else default_workspace()
    try:
        session = AdaptorConsoleSession(workspace, scheduler=not options.isolated)
        try:
            serve(session, options.port, open_path=options.file, read_only=options.read_only,
                  open_browser=not options.no_browser)
        finally:
            session.close()
    except SchemaxisError as problem:
        parser.exit(1, f'Schemaxis Studio: {problem.fault.code}: {problem}\n')
    except OSError as problem:
        parser.exit(1, f'Schemaxis Studio: {problem}\n')


def run_preview(parser, options):
    """Start the preview editor with its own server and detached runs."""
    try:
        from .server import make_server
    except ModuleNotFoundError as problem:
        if problem.name != 'schemaxis_core':
            raise
        parser.exit(2, "Studio needs the workflow core. From the source checkout, run "
                    "python -m pip install '.[studio]' ./core ./adaptors\n")
    server = make_server(options.port, options.file)
    print(f'Schemaxis Studio: {server.url}', flush=True)
    previous_term = signal.signal(signal.SIGTERM, end)
    try:
        if not options.no_browser:
            webbrowser.open(server.url)
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        server.server_close()
        server.studio.runs.close()


def main(argv=None):
    """Parse the desktop entry point and select the server for this launch."""
    parser = argparse.ArgumentParser(prog='schemaxis-studio', description=__doc__)
    parser.add_argument('file', nargs='?', type=Path, help='a workflow, parameters or document to open')
    parser.add_argument('--port', type=int, default=0, help='local port (default: any free port)')
    parser.add_argument('--no-browser', action='store_true', help='do not open a browser')
    parser.add_argument('--workspace', type=Path, metavar='DIR', help='workspace for full Studio')
    parser.add_argument('--read-only', action='store_true', help='open FILE for inspection in full Studio')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--preview', action='store_true', help='open the preview editor')
    mode.add_argument('--isolated', action='store_true', help='use original execution in full Studio')
    options = parser.parse_args(argv)
    if options.file is not None:
        options.file = options.file.expanduser().absolute()
    elif options.read_only:
        parser.error('--read-only requires a file to open')
    full_options = options.workspace is not None or options.read_only or options.isolated
    if options.preview and full_options:
        parser.error('--preview cannot be combined with full Studio options')
    if options.preview or (not full_options and preview_document(options.file)):
        run_preview(parser, options)
    else:
        run_desktop(parser, options)


if __name__ == '__main__':
    main()
