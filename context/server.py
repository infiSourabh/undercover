"""The context layer: a read-only MCP server for the files in this package."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from mangum import Mangum
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from context import library


def _guard(call: Callable) -> Callable:
    @wraps(call)
    def wrapped(*args, **kwargs):
        try:
            return call(*args, **kwargs)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    return wrapped


def build_server(for_lambda: bool = False) -> FastMCP:
    """A fresh server. On Lambda, the Function URL's host is accepted."""
    security = None
    if for_lambda:
        security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    server = FastMCP(
        "undercover-context",
        stateless_http=True,
        json_response=True,
        transport_security=security,
    )
    server.tool()(_guard(library.lookup_term))
    server.tool()(_guard(library.describe_fields))
    server.tool()(_guard(library.get_plan))
    server.tool()(_guard(library.get_claim_rules))
    server.tool()(_guard(library.search_reference_data))
    server.tool()(_guard(library.search_documents))
    server.tool()(_guard(library.read_section))
    return server


def handler(event: dict, context: Any) -> dict:
    """The Lambda handler. A new server serves each Function URL request."""
    app = build_server(for_lambda=True).streamable_http_app()
    return Mangum(app, lifespan="auto")(event, context)
