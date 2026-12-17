"""The Copilot's only way to call the app, with the handler's sign-in."""

from __future__ import annotations

import os
from http import HTTPStatus
from typing import Any

import httpx

BACKEND_URL = "http://localhost:8000"


class CopilotAuthError(Exception):
    """The app did not accept the handler's sign-in."""


class CopilotApiError(Exception):
    """The app refused a Copilot call."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def api_url() -> str:
    """The app the Copilot calls."""
    return os.getenv("UNDERCOVER_API", BACKEND_URL)


def send(
    method: str, path: str, token: str, body: dict[str, Any] | None = None
) -> httpx.Response:
    """Send one request as the handler. Never the agent's key."""
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=api_url(), timeout=60, headers=headers) as http:
        return http.request(method, path, json=body)


def _read(response: httpx.Response) -> Any:
    if response.status_code == HTTPStatus.UNAUTHORIZED:
        raise CopilotAuthError()
    if response.status_code >= HTTPStatus.BAD_REQUEST:
        payload = response.json()
        detail = (
            payload.get("detail", response.text)
            if isinstance(payload, dict)
            else response.text
        )
        raise CopilotApiError(response.status_code, str(detail))
    if response.status_code == HTTPStatus.NO_CONTENT or not response.content:
        return None
    return response.json()


def get(path: str, token: str) -> Any:
    """GET a path as the handler."""
    return _read(send("GET", path, token))


def post(path: str, token: str, body: dict[str, Any] | None = None) -> Any:
    """POST a path as the handler."""
    return _read(send("POST", path, token, body))


def get_me(token: str) -> dict[str, Any]:
    """Who is signed in, and the Copilot's model."""
    return get("/api/me", token)


def instructions(token: str) -> str:
    """The Copilot's instructions from the app."""
    return str(get("/api/copilot/instructions", token)["instructions"])


def start_step(conversation_id: str, token: str, body: dict[str, str]) -> str:
    """Open a working step on this turn."""
    saved = post(f"/api/conversations/{conversation_id}/steps", token, body)
    return str(saved["step_id"])


def finish_step(
    conversation_id: str, token: str, step_id: str, state: str, result: str
) -> None:
    """Finish a step."""
    post(
        f"/api/conversations/{conversation_id}/steps/{step_id}",
        token,
        {"state": state, "result": result},
    )


def pause_turn(
    conversation_id: str, token: str, body: dict[str, Any]
) -> dict[str, Any]:
    """Record a confirmation card on the current turn."""
    return post(f"/api/conversations/{conversation_id}/pause", token, body)


def record_turn(
    conversation_id: str, token: str, body: dict[str, Any]
) -> dict[str, Any]:
    """Store that a turn ended."""
    return post(f"/api/conversations/{conversation_id}/turn", token, body)
