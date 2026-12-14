# Copyright (C) 2026 David L. F. Gaden.
"""Layer 4, the small command line: check, plan or run a template written as JSON or YAML.

A run prints its summary when it ends; warnings go to the error stream as they happen.
An interrupt (Ctrl-C) or a request to end stops the run, which leaves its record."""
import argparse
import json
import logging
import os
import signal
import sys
import threading

from . import Fault, Session, assess, plan
from .documents import load_document


def main(arguments=None):
    parser = argparse.ArgumentParser(prog='schemaxis-core', description=__doc__)
    parser.add_argument('action', choices=('check', 'plan', 'run'))
    parser.add_argument('template', help='the template, a JSON or YAML file')
    parser.add_argument('parameters', nargs='?', help='the parameters, a JSON or YAML file')
    parser.add_argument('--folder', default='run', help='where a run writes its results')
    parser.add_argument('--no-readiness', action='store_true', help='skip the readiness checks')
    parser.add_argument('--report', action='store_true', help='include site facts and warnings in check JSON')
    parser.add_argument('--debug', action='store_true', help='also show what only a developer needs to see')
    options = parser.parse_args(arguments)
    logging.basicConfig(stream=sys.stderr, format='%(levelname)s: %(message)s',
                        level=logging.DEBUG if options.debug else logging.WARNING)
    try:
        documents = [load_document(path) if path is not None else None for path in (options.template, options.parameters)]
        if options.action == 'check':
            report = assess(*documents, readiness=not options.no_readiness, folder=options.folder)
            result = report['problems']
            if options.report:
                json.dump(report, sys.stdout, indent=1)
                print()
                return int(bool(result))
            for warning in report['warnings']:
                logging.warning(warning)
            for stage, site in report['applications'].items():
                if site and 'program' in site:
                    version = site.get('version', 'version not checked')
                    print(f"{stage}: {site['program']} ({version}), licence: {site['licence']}", file=sys.stderr)
                elif site and 'programs' in site:
                    for name, program in site['programs'].items():
                        print(f"{stage}: {name} at {program}, licence: {site['licence']}", file=sys.stderr)
                else:
                    print(f"{stage}: program and licence not yet known", file=sys.stderr)
        elif options.action == 'plan':
            result = plan(*documents).to_dict()
        else:
            with Session() as session:
                def stop(*_):
                    threading.Thread(target=session.stop).start()
                before = {sign: signal.signal(sign, stop) for sign in (signal.SIGINT, signal.SIGTERM)}
                try:
                    result = session.run(*documents, options.folder, not options.no_readiness,
                                         os.path.dirname(os.path.abspath(options.template)))['summary']
                finally:
                    for sign, handler in before.items():
                        signal.signal(sign, handler)
    except Fault as fault:
        result = [fault.to_dict()]
        if options.action == 'check' and options.report:
            json.dump({'problems': result, 'warnings': [], 'resources': None, 'applications': {}, 'states': None},
                      sys.stdout, indent=1)
            print()
            return 1
    json.dump(result, sys.stdout, indent=1)
    print()
    return 1 if isinstance(result, list) and result else 0


if __name__ == '__main__':
    sys.exit(main())
