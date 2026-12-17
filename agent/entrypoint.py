"""The agent as an AgentCore app: one payload, work on its own thread.

Importing this module opens nothing. The first request gets the process ready.
"""

from __future__ import annotations

import contextvars
import logging
import os
import random
import secrets
import threading
import uuid
from collections import defaultdict
from collections.abc import Callable
from http import HTTPStatus
from typing import Any

import httpx
from bedrock_agentcore.identity.auth import requires_api_key
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from starlette.exceptions import HTTPException

from agent import dispatcher, graph, tools
from agent.improver import drive, opening

logger = logging.getLogger(__name__)
_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)
_gate = threading.Lock()
_ready_lock = threading.Lock()
_turn: dict[str, Any] = {"running": False, "what": ""}
_ready = {"done": False}
_MIN_AT_ONCE = 1
_MAX_AT_ONCE = 25
_SET_NAMES = ("queue", "held_out")
_SCOPES = ("all", "tiny")
_KEY_REQUIRED = "A valid API key is required."
_CREDENTIAL_PREFIX = "AGENTCORE_CREDENTIAL_"
_CREDENTIAL_SUFFIX = "_NAME"

app = BedrockAgentCoreApp()


def _providers() -> list[tuple[str, str]]:
    """Each Runtime credential: the setting name and its Identity provider."""
    found: list[tuple[str, str]] = []
    for key, value in sorted(os.environ.items()):
        named = key.startswith(_CREDENTIAL_PREFIX) and key.endswith(_CREDENTIAL_SUFFIX)
        if named and value:
            name = key[len(_CREDENTIAL_PREFIX) : -len(_CREDENTIAL_SUFFIX)]
            if name:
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
    if not os.getenv("UNDERCOVER_API_KEY"):
        raise RuntimeError("UNDERCOVER_API_KEY is missing.")
    graph.checkpointer()
    _stop_leftovers()


def _ensure_ready() -> None:
    """Get ready once. A failure leaves the next request to try again."""
    if _ready["done"]:
        return
    with _ready_lock:
        if _ready["done"]:
            return
        _prepare()
        _ready["done"] = True


def _stop_leftovers() -> None:
    """A restart leaves no run or open round marked as still going."""
    try:
        with tools.backend() as client:
            client.post("/api/runs/stop", json={"status": "stopped"}).raise_for_status()
            client.post("/api/rounds/stop-open").raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("Could not mark leftover work stopped: %s", exc)


def _authorized(context: Any) -> bool:
    if _on_runtime():
        return True
    headers = getattr(context, "request_headers", None) or {}
    given = str(headers.get("Authorization", ""))
    expected = os.getenv("UNDERCOVER_API_KEY", "")
    prefix = "Bearer "
    if not given.startswith(prefix) or not expected:
        return False
    token = given[len(prefix) :]
    if len(token) != len(expected):
        return False
    return secrets.compare_digest(token, expected)


def _claim_turn(what: str) -> bool:
    with _gate:
        if _turn["running"]:
            return False
        _turn["running"] = True
        _turn["what"] = what
        return True


def _release_turn() -> None:
    with _gate:
        _turn["running"] = False
        _turn["what"] = ""


def _busy_detail() -> str:
    with _gate:
        return f"A {_turn['what']} is already going."


def _model_name() -> str:
    return tools.model_name() or tools.DEFAULT_MODEL


def _reasoning() -> str:
    return "default" if tools.model_name() else "low"


def _busy() -> list[str]:
    return [claim_id for claim_id, lock in _locks.items() if lock.locked()]


def _finish(run_id: str, status: str) -> None:
    try:
        with tools.backend() as client:
            client.post(
                f"/api/runs/{run_id}/finish", json={"status": status}
            ).raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("Could not finish %s: %s", run_id, exc)


def _create_run(kind: str, n: int, set_name: str, scope: str) -> str:
    with tools.backend() as client:
        created = client.post(
            "/api/runs",
            json={
                "kind": kind,
                "n": n,
                "set_name": set_name,
                "scope": scope,
                "model": _model_name(),
                "reasoning": _reasoning(),
            },
        )
        created.raise_for_status()
        return str(created.json()["run_id"])


def _work_run(run_id: str, n: int) -> None:
    try:
        dispatcher.dispatch(run_id, n, busy=_busy())
        _finish(run_id, "finished")
    except Exception:
        _finish(run_id, "stopped")
        logger.exception("Run %s failed", run_id)
    finally:
        _release_turn()


def _load_claim(claim_id: str) -> dict[str, Any]:
    with tools.backend() as client:
        response = client.get(f"/api/claims/{claim_id}")
        response.raise_for_status()
        return response.json()


def _work(claim_id: str) -> None:
    with _locks[claim_id]:
        print(graph.work(claim_id)[0], flush=True)


def _report(claim_id: str) -> None:
    with tools.backend() as client:
        client.post(
            "/api/progress",
            json={"kind": "claim", "subject_id": claim_id},
        ).raise_for_status()


def _while_working(
    claim_id: str, work: Callable[[], None], interval: float = 60
) -> None:
    """Run work, and report the claim is still in hand until work ends."""
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(interval):
            try:
                _report(claim_id)
            except httpx.HTTPError as exc:
                logger.warning("Could not report %s: %s", claim_id, exc)

    threading.Thread(target=beat, daemon=True).start()
    try:
        work()
    finally:
        stop.set()


def _take(claim_id: str) -> str | None:
    """Take a sent-back claim. The refusal reason, or None when this caller got it."""
    with tools.backend() as client:
        response = client.post(f"/api/claims/{claim_id}/take")
    if response.status_code == httpx.codes.CONFLICT:
        return str(response.json()["detail"])
    response.raise_for_status()
    return None


def _resume_claim(claim_id: str) -> None:
    with _locks[claim_id]:

        def work() -> None:
            print(graph.resume(_load_claim(claim_id)), flush=True)

        _while_working(claim_id, work)


def run_round_evaluation(run_id: str, n: int) -> None:
    """Work one of the round's evaluations. The round already holds the lock."""
    context = contextvars.Context()
    context.run(dispatcher.dispatch, run_id, n, _busy())


def _round(handler_id: str) -> None:
    round_id = ""
    try:
        thread_id = str(uuid.uuid4())
        with tools.backend() as client:
            created = client.post("/api/rounds/record", json={"thread_id": thread_id})
            created.raise_for_status()
            round_id = str(created.json()["round_id"])
        opening(round_id)
        drive(round_id, handler_id, None)
    except Exception:
        logger.exception("Round %s failed", round_id)
    finally:
        _release_turn()


def _resume(round_id: str, handler_id: str, decision: str, reason: str) -> None:
    try:
        with tools.backend() as client:
            client.post(
                f"/api/rounds/{round_id}/decision",
                json={
                    "handler_id": handler_id,
                    "decision": decision,
                    "reason": reason,
                },
            ).raise_for_status()
        drive(round_id, handler_id, {"type": decision, "message": reason})
    except Exception:
        logger.exception("Round %s could not resume", round_id)
    finally:
        _release_turn()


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


def _count(payload: dict[str, Any]) -> int:
    if "n" not in payload:
        raise ValueError("n is missing")
    n = payload["n"]
    if isinstance(n, bool) or not isinstance(n, int):
        raise ValueError("n must be from 1 to 25")
    if n < _MIN_AT_ONCE or n > _MAX_AT_ONCE:
        raise ValueError("n must be from 1 to 25")
    return n


def _one_of(payload: dict[str, Any], name: str, allowed: tuple[str, ...]) -> str:
    if name not in payload:
        raise ValueError(f"{name} is missing")
    value = payload[name]
    if value not in allowed:
        raise ValueError(f"{name} must be {' or '.join(allowed)}")
    return str(value)


def _reason(payload: dict[str, Any]) -> str:
    if "reason" not in payload or not isinstance(payload["reason"], str):
        raise ValueError("reason is missing")
    return payload["reason"]


def _health(_payload: dict[str, Any]) -> dict[str, bool]:
    return {"healthy": True}


def _run_claim(payload: dict[str, Any]) -> dict[str, bool]:
    claim_id = _text(payload, "claim_id")
    return _accept("run_claim", lambda: _work(claim_id))


def _resume_one(payload: dict[str, Any]) -> dict[str, Any]:
    claim_id = _text(payload, "claim_id")
    claim = _load_claim(claim_id)
    if not graph.is_paused(claim):
        return {"refused": "This claim is not paused."}
    if claim.get("status") == "sent_back":
        reason = _take(claim_id)
        if reason:
            return {"refused": reason}
    return _accept("resume_claim", lambda: _resume_claim(claim_id))


def _start_run(
    kind: str, n: int, set_name: str, scope: str, what: str
) -> dict[str, Any]:
    if not _claim_turn(what):
        return {"refused": _busy_detail()}
    try:
        run_id = _create_run(kind, n, set_name, scope)
    except Exception:
        _release_turn()
        raise
    try:
        accepted = _accept(what, lambda: _work_run(run_id, n))
    except Exception:
        _finish(run_id, "stopped")
        _release_turn()
        raise
    return {**accepted, "run_id": run_id}


def _start_dispatch(payload: dict[str, Any]) -> dict[str, Any]:
    return _start_run("dispatch", _count(payload), "", "", "dispatch")


def _start_evaluation(payload: dict[str, Any]) -> dict[str, Any]:
    return _start_run(
        "evaluation",
        _count(payload),
        _one_of(payload, "set_name", _SET_NAMES),
        _one_of(payload, "scope", _SCOPES),
        "evaluation",
    )


def _start_round(payload: dict[str, Any]) -> dict[str, Any]:
    handler_id = _text(payload, "handler_id")
    if not _claim_turn("round"):
        return {"refused": _busy_detail()}
    return _accept("round", lambda: _round(handler_id))


def _carry(
    round_id: str, handler_id: str, decision: str, reason: str
) -> dict[str, Any]:
    if not _claim_turn("round"):
        return {"refused": _busy_detail()}
    return _accept("round", lambda: _resume(round_id, handler_id, decision, reason))


def _approve(payload: dict[str, Any]) -> dict[str, Any]:
    return _carry(
        _text(payload, "round_id"), _text(payload, "handler_id"), "approve", ""
    )


def _reject(payload: dict[str, Any]) -> dict[str, Any]:
    return _carry(
        _text(payload, "round_id"),
        _text(payload, "handler_id"),
        "reject",
        _reason(payload),
    )


def _stop_round(payload: dict[str, Any]) -> dict[str, bool]:
    _text(payload, "round_id")
    return {"accepted": True}


_OPERATIONS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "health": _health,
    "run_claim": _run_claim,
    "resume_claim": _resume_one,
    "start_dispatch": _start_dispatch,
    "start_evaluation": _start_evaluation,
    "start_round": _start_round,
    "approve_proposal": _approve,
    "reject_proposal": _reject,
    "stop_round": _stop_round,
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
    operation = _operation(payload)
    if operation != "health" and not _authorized(context):
        raise HTTPException(HTTPStatus.UNAUTHORIZED, _KEY_REQUIRED)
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
