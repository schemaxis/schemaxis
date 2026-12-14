# Copyright (C) 2026 David L. F. Gaden.
"""Read workflow input files as plain data."""
import json
import math
from pathlib import Path
import re

from .faults import Fault

_YAML_TAG = 'tag:yaml.org,2002:'
_YAML_DEPTH = 128
_YAML_NODES = 100_000
_YAML_INT = re.compile(r'^(?:[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)$')
_YAML_FLOAT = re.compile(
    r'^(?:[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?'
    r'|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$')


def load_document(path):
    """Read UTF-8 JSON, or YAML for a .yaml or .yml path."""
    path = Path(path)
    try:
        source = path.read_text(encoding='utf-8')
    except OSError as error:
        raise Fault('DOCUMENT_READ_FAILED', 'check that the document path exists and can be read',
                    path=str(path), detail=str(error)) from None
    except UnicodeError as error:
        raise Fault('DOCUMENT_ENCODING', 'save the document as UTF-8',
                    path=str(path), detail=str(error)) from None
    if path.suffix.lower() in ('.yaml', '.yml'):
        return _load_yaml(source, str(path))
    try:
        return json.loads(source)
    except json.JSONDecodeError as error:
        raise Fault('INVALID_JSON', error.msg, path=str(path),
                    line=error.lineno, column=error.colno) from None
    except (ValueError, RecursionError) as error:
        raise Fault('INVALID_JSON', str(error), path=str(path)) from None


def _yaml_fault(code, message, path, mark=None):
    """Point a fault to its YAML source, using one-based line and column numbers."""
    position = {} if mark is None else {'line': mark.line + 1, 'column': mark.column + 1}
    return Fault(code, message, path=path, **position)


def _load_yaml(source, path):
    """Read a bounded, JSON-compatible subset of YAML with the optional safe parser."""
    try:
        import yaml
    except ImportError:
        raise Fault('YAML_UNAVAILABLE', 'install schemaxis-core[yaml] or supply a JSON document',
                    path=path) from None

    class Loader(yaml.SafeLoader):
        """Restrict YAML composition and construction to plain document data."""

        # Keep the bounds per loader and use a private resolver table.
        depth = 0
        nodes = 0
        yaml_implicit_resolvers = {
            first: [(tag, pattern) for tag, pattern in resolvers
                    if tag.removeprefix(_YAML_TAG) not in ('bool', 'int', 'float')]
            for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
        }

        def compose_document(self):
            """Use the same scalar interpretation for every document."""
            event = self.peek_event()
            if event.version not in (None, (1, 2)):
                raise _yaml_fault('UNSUPPORTED_YAML', 'use the YAML 1.2 version directive or remove it',
                                  path, event.start_mark)
            return super().compose_document()

        def compose_node(self, parent, index):
            """Reject YAML extensions and bound the tree before constructing values."""
            event = self.peek_event()
            if event.anchor is not None or getattr(event, 'tag', None) is not None:
                raise _yaml_fault('UNSUPPORTED_YAML', 'expand anchors and aliases and remove explicit tags',
                                  path, event.start_mark)
            self.nodes += 1
            if self.depth >= _YAML_DEPTH or self.nodes > _YAML_NODES:
                raise _yaml_fault('DOCUMENT_LIMIT', 'split the YAML document into smaller or shallower data',
                                  path, event.start_mark)
            self.depth += 1
            try:
                return super().compose_node(parent, index)
            finally:
                self.depth -= 1

        def construct_mapping(self, node, deep=False):
            """Build a dictionary with unique string keys."""
            result = {}
            for key_node, value_node in node.value:
                if key_node.tag != _YAML_TAG + 'str':
                    raise _yaml_fault('INVALID_YAML_KEY', 'use a string key, quoting a scalar if needed',
                                      path, key_node.start_mark)
                key = key_node.value
                if key in result:
                    raise _yaml_fault('DUPLICATE_KEY', f'remove the duplicate YAML key {key!r}',
                                      path, key_node.start_mark)
                result[key] = self.construct_object(value_node, deep=deep)
            return result

        def construct_object(self, node, deep=False):
            """Construct finite JSON data only, using YAML 1.2-style numeric scalars."""
            tag = node.tag.removeprefix(_YAML_TAG)
            if tag not in ('null', 'bool', 'int', 'float', 'str', 'seq', 'map'):
                raise _yaml_fault('INVALID_YAML_VALUE', 'use a JSON-compatible value, quoting dates and times',
                                  path, node.start_mark)
            if tag == 'int':
                try:
                    return int(node.value, 0 if node.value.startswith(('0o', '0x')) else 10)
                except ValueError:
                    raise _yaml_fault('INVALID_YAML_VALUE', 'use a smaller integer or quote it as text',
                                      path, node.start_mark) from None
            value = super().construct_object(node, deep=deep)
            if isinstance(value, float) and not math.isfinite(value):
                raise _yaml_fault('INVALID_YAML_VALUE', 'use a finite number or quote it as text',
                                  path, node.start_mark)
            return value

    Loader.add_implicit_resolver(_YAML_TAG + 'bool', re.compile(r'^(?:true|True|TRUE|false|False|FALSE)$'), 'tTfF')
    Loader.add_implicit_resolver(_YAML_TAG + 'int', _YAML_INT, '-+0123456789')
    Loader.add_implicit_resolver(_YAML_TAG + 'float', _YAML_FLOAT, '-+0123456789.')
    try:
        return yaml.load(source, Loader=Loader)
    except yaml.YAMLError as error:
        raise _yaml_fault('INVALID_YAML', getattr(error, 'problem', None) or str(error),
                          path, getattr(error, 'problem_mark', None)) from None
