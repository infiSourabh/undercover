"""Check a handler's sign-in, and the key on the agent's own calls."""

from __future__ import annotations

import os
import secrets
from typing import Any

import jwt
from fastapi import HTTPException, Request
from jwt import PyJWKClient
from sqlalchemy import Engine, select

from backend.db import handlers

CANNOT_SIGN_OFF = "You can't sign off a payout over the limit."
KEY_REQUIRED = "A valid API key is required."
_SHARED = {
    "/api/claims",
    "/api/evaluations",
    "/api/dispatches/current",
    "/api/policy-wording",
    "/api/instructions",
    "/api/configurations",
    "/api/settings",
    "/api/handlers",
    "/api/rounds",
    "/api/agent/openapi.json",
}
_ONE_SEGMENT = {"claims", "evaluations", "configurations", "rounds", "policies"}
_ONE_ID = 3
_COPILOT_GET = {
    "/api/me",
    "/api/copilot/instructions",
    "/api/over-limit-sign-offs",
    "/api/run-measures",
}


def jwks_client(url: str) -> PyJWKClient | None:
    """The public keys for this Supabase project, or none when sign-in is unset."""
    if not url:
        return None
    return PyJWKClient(f"{url.rstrip('/')}/auth/v1/.well-known/jwks.json")


def supabase_url() -> str:
    """The Supabase URL, read once when the app is created."""
    return os.getenv("VITE_SUPABASE_URL", "")


def _handler(engine: Engine, email: str) -> dict[str, Any] | None:
    with engine.connect() as conn:
        row = conn.execute(select(handlers).where(handlers.c.email == email)).first()
    if row is None:
        return None
    return {
        "handler_id": row.handler_id,
        "name": row.name,
        "email": row.email,
        "can_approve_over_limit": bool(row.can_approve_over_limit),
    }


def require_handler(request: Request) -> dict[str, Any]:
    """The signed-in handler, or 401 when the token is missing or unknown."""
    header = request.headers.get("authorization", "")
    token = ""
    if header.startswith("Bearer "):
        token = header.removeprefix("Bearer ").strip()
    client: PyJWKClient | None = request.app.state.jwks
    if not token or client is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    try:
        key = client.get_signing_key_from_jwt(token)
        payload = jwt.decode(
            token, key.key, algorithms=["RS256", "ES256"], audience="authenticated"
        )
    except (jwt.PyJWTError, OSError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Sign in to continue.") from exc
    handler = _handler(request.app.state.engine, str(payload.get("email", "")))
    if handler is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    return handler


def require_senior(request: Request) -> dict[str, Any]:
    """A handler who can sign off a payout over the limit."""
    handler = require_handler(request)
    if not handler["can_approve_over_limit"]:
        raise HTTPException(status_code=403, detail=CANNOT_SIGN_OFF)
    return handler


def require_copilot_handler(request: Request) -> dict[str, Any]:
    """The signed-in handler. A request that also carries the agent's key is refused."""
    if key_matches(request):
        raise HTTPException(status_code=401, detail=KEY_REQUIRED)
    return require_handler(request)


def key_matches(request: Request) -> bool:
    """True when the request carries the key. A missing key never matches."""
    expected = os.getenv("UNDERCOVER_API_KEY", "")
    given = request.headers.get("x-api-key", "")
    if not expected or len(given) != len(expected):
        return False
    return secrets.compare_digest(given, expected)


def require_agent(request: Request) -> None:
    """Refuse a request that does not carry the agent's key."""
    if not key_matches(request):
        raise HTTPException(status_code=401, detail=KEY_REQUIRED)


def require_reader(request: Request) -> None:
    """Accept the agent's key or a signed-in handler."""
    if key_matches(request):
        return
    require_handler(request)


def _claim_action(method: str, path: str) -> bool:
    return (
        method == "POST"
        and path.startswith("/api/claims/")
        and path.endswith(("/sign-off", "/run", "/send-back"))
    )


def _round_action(method: str, path: str) -> bool:
    return (
        method == "POST"
        and path.startswith("/api/rounds/")
        and path.endswith(("/stop", "/approve", "/reject"))
    )


def _handler_action(method: str, path: str) -> bool:
    """Dashboard actions. The route itself requires the signed-in handler."""
    if method == "PUT" and path == "/api/settings":
        return True
    if method == "POST" and path in {
        "/api/dispatches",
        "/api/evaluations",
        "/api/rounds",
    }:
        return True
    return _claim_action(method, path) or _round_action(method, path)


def _shared_read(method: str, path: str) -> bool:
    """Reads the dashboard and the agent both use."""
    if method != "GET":
        return False
    if path in _SHARED:
        return True
    parts = [part for part in path.split("/") if part]
    if len(parts) == _ONE_ID and parts[0] == "api" and parts[1] in _ONE_SEGMENT:
        return True
    if parts[:2] == ["api", "claims"] and parts[-1] == "activity":
        return True
    return parts[:2] == ["api", "documents"] and "sections" in parts


def _copilot_route(method: str, path: str) -> bool:
    """Reads and writes that are the signed-in handler's, never the agent's."""
    if method == "GET" and path in _COPILOT_GET:
        return True
    if method == "POST" and path == "/api/customers/search":
        return True
    parts = [part for part in path.split("/") if part]
    if parts[:2] == ["api", "conversations"]:
        return True
    return (
        method == "GET"
        and len(parts) == _ONE_ID
        and parts[0] == "api"
        and parts[1] in {"customers", "runs"}
    )


def guard_request(request: Request) -> None:
    """Apply the key and the handler rules. Health stays open."""
    path = request.url.path
    if path == "/api/health" or not path.startswith("/api/"):
        return
    if _copilot_route(request.method, path):
        return
    if _handler_action(request.method, path):
        return
    if _shared_read(request.method, path):
        require_reader(request)
        return
    require_agent(request)
