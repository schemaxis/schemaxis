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
from .catalogue import describe_operation, describe_workflow, find_operation
from .documents import load_document

DISTRIBUTIONS = ('schemaxis', 'schemaxis-core', 'schemaxis-adaptors')


def installed_versions():
    """Name each installed Schemaxis distribution with its version, the umbrella package first."""
    from importlib.metadata import PackageNotFoundError, version
    found = []
    for name in DISTRIBUTIONS:
        try:
            found.append(f'{name} {version(name)}')
        except PackageNotFoundError:
            pass
    if not found:
        return 'schemaxis-core (not installed, so no version is recorded)'
    return found[0] + (f" ({', '.join(found[1:])})" if found[1:] else '')


class VersionAction(argparse.Action):
    """Read the package metadata only when the version is asked for."""
    def __call__(self, parser, namespace, values, option_string=None):
        print(installed_versions())
        parser.exit()


DISCOVERY = {
    'describe': 'show how to author a workflow and its parameters',
    'find': 'search installed operations by name or meaning',
    'operation': 'show an operation contract and its document fragment',
}


def discovery(program, action, arguments):
    """Print catalogue data as JSON without starting native applications."""
    parser = argparse.ArgumentParser(prog=f'{program} {action}', description=DISCOVERY[action])
    if action == 'find':
        parser.add_argument('keywords', nargs='*', help='words to search for, or omit to list operations')
    if action == 'operation':
        parser.add_argument('name', help='exact operation name from find')
    if action in ('find', 'operation'):
        parser.add_argument('--adaptor', help='restrict the search to this adaptor')
        parser.add_argument('--kind', help='restrict the search to this operation kind')
    options = parser.parse_args(arguments)

    if action == 'describe':
        result = describe_workflow()
    elif action == 'find':
        result = find_operation(' '.join(options.keywords), options.adaptor, options.kind)
    else:
        matches = [row for row in find_operation(options.name, options.adaptor, options.kind)['operations']
                   if row['name'] == options.name]
        if not matches:
            parser.error(f'No operation {options.name!r} matches. Use {program} find to search.')
        if len(matches) > 1:
            choices = ', '.join(f"{row['adaptor']}/{row['kind']}" for row in matches)
            parser.error(f'Multiple operations named {options.name!r}: {choices}. Use --adaptor or --kind.')
        row = matches[0]
        result = describe_operation(row['adaptor'], row['kind'], row['name'])
    print(json.dumps(result, indent=1))
    return 0


def main(arguments=None):
    arguments = sys.argv[1:] if arguments is None else arguments
    program = 'schemaxis' if os.path.basename(sys.argv[0]) == 'schemaxis' else 'schemaxis-core'
    if arguments and arguments[0] in DISCOVERY:
        return discovery(program, arguments[0], arguments[1:])
    parser = argparse.ArgumentParser(
        prog=program, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='Discovery commands:\n' + '\n'.join(
            f'  {action:<10} {description}' for action, description in DISCOVERY.items()))
    parser.add_argument('--version', action=VersionAction, nargs=0, help='show the installed versions and exit')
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
