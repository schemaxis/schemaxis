# Copyright (C) 2026 David L. F. Gaden.
"""Start Studio on this machine: `schemaxis-studio [file]`. Closing it leaves its runs going."""
import argparse
import signal
import webbrowser


def end(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(prog='schemaxis-studio', description=__doc__)
    parser.add_argument('file', nargs='?', help='a workflow, parameters or document to open')
    parser.add_argument('--port', type=int, default=0, help='local port (default: any free port)')
    parser.add_argument('--no-browser', action='store_true', help='do not open a browser')
    options = parser.parse_args(argv)
    try:
        from .server import make_server
    except ModuleNotFoundError as problem:
        if problem.name != 'schemaxis_core':
            raise
        parser.exit(2, "Studio needs the workflow core. From the source checkout, run "
                    "python -m pip install '.[studio]' ./core ./adaptors\n")
    server = make_server(options.port, options.file)
    print(f'Schemaxis Studio: {server.url}', flush=True)
    signal.signal(signal.SIGTERM, end)
    if not options.no_browser:
        webbrowser.open(server.url)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.studio.runs.close()


if __name__ == '__main__':
    main()
