# Copyright (C) 2026 David L. F. Gaden.
"""Layer 4, discovery and authoring guidance from installed adaptor declarations."""

from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from schemaxis_core.catalogue import describe_operation as operation
from schemaxis_core.catalogue import describe_workflow, find_operation


def describe_operation(adaptor: str, kind: str, name: str) -> dict[str, Any]:
    """Show the operation contract and how to place it inside its adaptor document."""
    try:
        return operation(adaptor, kind, name)
    except LookupError as error:
        raise ToolError(str(error)) from error
