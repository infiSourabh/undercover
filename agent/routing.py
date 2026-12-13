"""Which route a claim graph uses, chosen when the graph is built."""

from __future__ import annotations

import os
from contextvars import ContextVar, Token
from typing import Any, Protocol
from weakref import WeakKeyDictionary

from langgraph.graph.state import CompiledStateGraph

from agent import memory
from agent.direct import DirectRoute
from agent.gateway import GatewayRoute


class Route(Protocol):
    """One way the model's tools and the payment reach a service."""

    store: Any
    model_tools: list

    def call(self, target: str, operation: str, arguments: dict) -> str:
        """Call one operation and return its text."""
        ...


_current: ContextVar[Route | None] = ContextVar("undercover_route", default=None)
_bound: WeakKeyDictionary[CompiledStateGraph, Route] = WeakKeyDictionary()


def choose_route() -> Route:
    """The Gateway when its URL is set, otherwise the app and the context layer."""
    context_url = os.getenv("UNDERCOVER_CONTEXT") or "http://127.0.0.1:8006/mcp"
    memory_id = os.getenv("UNDERCOVER_MEMORY_ID", "")
    gateway_url = os.getenv("UNDERCOVER_GATEWAY_URL", "")
    store = memory.open_store(memory_id) if memory_id else None
    if gateway_url:
        return GatewayRoute(gateway_url, context_url, memory_id, store)
    return DirectRoute(context_url, memory_id, store)


def bind(compiled: CompiledStateGraph, route: Route) -> None:
    """Remember the route a compiled graph was built with."""
    _bound[compiled] = route


def bound(compiled: CompiledStateGraph) -> Route:
    """Return the route bound to a compiled graph."""
    return _bound[compiled]


def set_route(route: Route) -> Token[Route | None]:
    """Use this route for tool calls on the current thread."""
    return _current.set(route)


def reset_route(token: Token[Route | None]) -> None:
    """Restore the route that was current before set_route."""
    _current.reset(token)


def active_route() -> Route:
    """The route for this thread, or the direct route outside a claim graph."""
    current = _current.get()
    if current is not None:
        return current
    context_url = os.getenv("UNDERCOVER_CONTEXT") or "http://127.0.0.1:8006/mcp"
    memory_id = os.getenv("UNDERCOVER_MEMORY_ID", "")
    return DirectRoute(context_url, memory_id)
