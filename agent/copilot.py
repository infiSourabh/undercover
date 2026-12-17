"""The Copilot as an AgentCore app: one payload, work on its own thread.

Importing this module opens nothing. The first request gets the process ready.
"""

from __future__ import annotations

import logging
import os
import random
import threading
from collections.abc import Callable
from http import HTTPStatus
from typing import Any

from bedrock_agentcore.identity.auth import requires_api_key
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from starlette.exceptions import HTTPException

from agent import copilot_api, copilot_graph, graph

logger = logging.getLogger(__name__)
_ready_lock = threading.Lock()
_ready = {"done": False}
_CREDENTIAL_PREFIX = "AGENTCORE_CREDENTIAL_"
_CREDENTIAL_SUFFIX = "_NAME"
_FETCH = {"OPENROUTER_API_KEY", "DATABASE_URL"}

app = BedrockAgentCoreApp()


def _providers() -> list[tuple[str, str]]:
    """Identity credentials this app fetches: the model key and the database."""
    found: list[tuple[str, str]] = []
    for key, value in sorted(os.environ.items()):
        named = key.startswith(_CREDENTIAL_PREFIX) and key.endswith(_CREDENTIAL_SUFFIX)
        if named and value:
            name = key[len(_CREDENTIAL_PREFIX) : -len(_CREDENTIAL_SUFFIX)]
            if name in _FETCH:
                found.append((name, value))
    return found


def _on_runtime() -> bool:
    return bool(_providers())


def _fetch(name: str, provider: str) -> None:
    """Fetch one credential while this request is running."""

    @requires_api_key(provider_name=provider)
    def read(*, api_key: str) -> str:
        return api_key

    os.environ[name] = read()  # pyright: ignore[reportCallIssue]


def _prepare() -> None:
    if _on_runtime():
        random.seed(os.urandom(16))
        for name, provider in _providers():
            _fetch(name, provider)
    graph.checkpointer()


def _ensure_ready() -> None:
    """Get ready once. A failure leaves the next request to try again."""
    if _ready["done"]:
        return
    with _ready_lock:
        if _ready["done"]:
            return
        _prepare()
        _ready["done"] = True


def _accept(name: str, work: Callable[[], None]) -> dict[str, bool]:
    task_id = app.add_async_task(name)

    def run() -> None:
        try:
            work()
        except Exception:
            logger.exception("%s failed", name)
        finally:
            app.complete_async_task(task_id)

    threading.Thread(target=run, daemon=True).start()
    return {"accepted": True}


def _text(payload: dict[str, Any], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is missing")
    return value


def _take_token(payload: dict[str, Any]) -> str:
    token = payload.pop("token", None)
    if not isinstance(token, str) or not token.strip():
        raise ValueError("token is missing")
    return token


def _mark_failed(conversation_id: str, turn_id: str, token: str) -> None:
    try:
        copilot_api.record_turn(
            conversation_id,
            token,
            {
                "turn_id": turn_id,
                "status": "failed",
                "answer": "Something went wrong.",
                "model_calls": 0,
                "cost": 0,
                "seconds": 0,
            },
        )
    except (copilot_api.CopilotApiError, copilot_api.CopilotAuthError):
        logger.warning("Could not mark the Copilot turn failed")


def _run_turn(conversation_id: str, turn_id: str, message: str, token: str) -> None:
    try:
        copilot_graph.run(conversation_id, turn_id, message, token)
    except Exception:
        logger.exception("Copilot turn failed")
        _mark_failed(conversation_id, turn_id, token)


def _run_resume(conversation_id: str, turn_id: str, accepted: bool, token: str) -> None:
    try:
        copilot_graph.resume(conversation_id, turn_id, accepted, token)
    except Exception:
        logger.exception("Copilot resume failed")
        _mark_failed(conversation_id, turn_id, token)


def _health(_payload: dict[str, Any]) -> dict[str, bool]:
    return {"healthy": True}


def _turn(payload: dict[str, Any]) -> dict[str, bool]:
    token = _take_token(payload)
    conversation_id = _text(payload, "conversation_id")
    turn_id = _text(payload, "turn_id")
    message = _text(payload, "message")
    return _accept(
        "turn",
        lambda: _run_turn(conversation_id, turn_id, message, token),
    )


def _resume(payload: dict[str, Any]) -> dict[str, bool]:
    token = _take_token(payload)
    conversation_id = _text(payload, "conversation_id")
    turn_id = _text(payload, "turn_id")
    if "accepted" not in payload or not isinstance(payload["accepted"], bool):
        raise ValueError("accepted is missing")
    accepted = bool(payload["accepted"])
    return _accept(
        "resume",
        lambda: _run_resume(conversation_id, turn_id, accepted, token),
    )


_OPERATIONS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "health": _health,
    "turn": _turn,
    "resume": _resume,
}


def _operation(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise HTTPException(HTTPStatus.BAD_REQUEST, "operation is missing")
    operation = payload.get("operation")
    if not isinstance(operation, str) or not operation:
        raise HTTPException(HTTPStatus.BAD_REQUEST, "operation is missing")
    return operation


@app.entrypoint
def invoke(payload: dict[str, Any], context: Any) -> dict[str, Any]:
    """Answer one operation. The work itself runs on a thread of its own."""
    del context
    operation = _operation(payload)
    try:
        _ensure_ready()
    except Exception as exc:
        raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc)) from exc
    handler = _OPERATIONS.get(operation)
    if handler is None:
        raise HTTPException(HTTPStatus.BAD_REQUEST, f"Unknown operation: {operation}")
    try:
        return handler(payload)
    except ValueError as exc:
        raise HTTPException(HTTPStatus.BAD_REQUEST, str(exc)) from exc
