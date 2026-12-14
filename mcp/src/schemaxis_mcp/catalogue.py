# Copyright (C) 2026 David L. F. Gaden.
"""Layer 4, discovery and authoring guidance from installed adaptor declarations."""

from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from schemaxis_core import installed, operations
from schemaxis_core.planning import PARAMETERS, WORKFLOW


def describe_workflow() -> dict[str, Any]:
    """Show how to author a workflow and its optional parameters."""
    return {
        'template': {'version': WORKFLOW, 'maxStates': 2, 'settings': {'distance': 0},
                     'stages': [{'id': 'stage', 'document': {'version': '<adaptor document version>'}}]},
        'parameters': {'version': PARAMETERS,
                       'settings': {'distance': {'$analytic': {'type': 'values', 'values': [0, 1]}}}},
        'guidance': 'Replace document with the adaptor document. Use find_operation and describe_operation '
                    'to find the document version, collection and fragments. Stage IDs are unique. '
                    'Set maxStates to allow the number of sweep states. A parameter replaces a variable declared in the same section of the template. '
                    'Use {"$expr": "distance"} in an option to use that value in each state.',
        'documentVersions': sorted(installed()),
    }


def find_operation(query: str = '', adaptor: str | None = None, kind: str | None = None) -> dict[str, Any]:
    """Find an operation by name, meaning or search terms. An empty query lists operations."""
    matches = operations(query, adaptor=adaptor, kind=kind)
    return {'operations': [
        {'adaptor': row['adaptor'], 'kind': row['kind'], 'name': row['name'],
         'documentVersion': row['documentVersion'], 'meaning': row['definition']['meaning']}
        for row in matches
    ]}


def describe_operation(adaptor: str, kind: str, name: str) -> dict[str, Any]:
    """Show the operation contract and how to place it inside its adaptor document."""
    for row in operations(adaptor=adaptor, kind=kind):
        if row['name'] == name:
            return {'adaptor': row['adaptor'], 'kind': row['kind'], 'name': row['name'],
                    'documentVersion': row['documentVersion'], 'definition': row['definition'],
                    'collection': row['collection'], 'fragment': row['fragment'],
                    'guidance': 'Replace values in angle brackets. Omit optional options unless needed.'}
    raise ToolError(f'No operation {adaptor}/{kind}/{name} in the installed vocabulary')
