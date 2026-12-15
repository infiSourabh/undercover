"""The agent's service: one claim, a dispatch, an evaluation, or a round."""

from __future__ import annotations

import contextvars
import logging
import os
import sys
import threading
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from agent import dispatcher, graph, tools
from agent.improver import drive, opening

logger = logging.getLogger(__name__)
_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)
_gate = threading.Lock()
_turn = {"running": False, "what": ""}


class DispatchBody(BaseModel):
    n: int = Field(ge=1, le=25)


class EvaluationBody(BaseModel):
    n: int = Field(ge=1, le=25)
    set_name: Literal["queue", "held_out"]
    scope: Literal["all", "tiny"]


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    if not os.getenv("UNDERCOVER_API_KEY"):
        print("UNDERCOVER_API_KEY is missing.", file=sys.stderr)
        raise RuntimeError("UNDERCOVER_API_KEY is missing.")
    _stop_running()
    yield


app = FastAPI(title="UnderCover Agent", lifespan=_lifespan)


def _stop_running() -> None:
    """A restart leaves no run marked as still going."""
    try:
        with tools.backend() as client:
            client.post("/api/runs/stop", json={"status": "stopped"}).raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("Could not mark running runs stopped: %s", exc)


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


def _run(kind: str, n: int, set_name: str, scope: str) -> None:
    run_id = ""
    try:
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
            run_id = str(created.json()["run_id"])
        dispatcher.dispatch(run_id, n, busy=_busy())
        _finish(run_id, "finished")
    except Exception:
        if run_id:
            _finish(run_id, "stopped")
        logger.exception("Run %s failed", run_id)
    finally:
        _release_turn()


def _finish(run_id: str, status: str) -> None:
    try:
        with tools.backend() as client:
            client.post(
                f"/api/runs/{run_id}/finish", json={"status": status}
            ).raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("Could not finish %s: %s", run_id, exc)


def _start_run(body: dict[str, Any], what: str) -> dict[str, str]:
    if not _claim_turn(what):
        raise HTTPException(status_code=409, detail=_busy_detail())
    threading.Thread(target=_run, kwargs=body, daemon=True).start()
    return {"status": "accepted"}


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


def _while_working(claim_id: str, work, interval: float = 60) -> None:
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


def _start(claim_id: str) -> dict[str, str]:
    threading.Thread(target=_work, args=(claim_id,), daemon=True).start()
    return {"status": "accepted"}


@app.get("/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the agent's service is running."""
    return {"status": "ok"}


@app.post("/claims/{claim_id}/run", operation_id="run_claim", status_code=202)
def run_claim(claim_id: str) -> dict[str, str]:
    """Work one claim on a background thread."""
    return _start(claim_id)


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str) -> dict[str, str]:
    """Resume a paused claim. A claim that is not paused is refused."""
    claim = _load_claim(claim_id)
    if not graph.is_paused(claim):
        raise HTTPException(status_code=409, detail="This claim is not paused.")
    if claim.get("status") == "sent_back":
        reason = _take(claim_id)
        if reason:
            raise HTTPException(status_code=409, detail=reason)
    threading.Thread(target=_resume_claim, args=(claim_id,), daemon=True).start()
    return {"status": "accepted"}


@app.post("/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(body: DispatchBody) -> dict[str, str]:
    """Accept a dispatch, then create it and work it in the background."""
    return _start_run(
        {"kind": "dispatch", "n": body.n, "set_name": "", "scope": ""}, "dispatch"
    )


@app.post("/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(body: EvaluationBody) -> dict[str, str]:
    """Accept an evaluation, then create it and work it in the background."""
    return _start_run(
        {
            "kind": "evaluation",
            "n": body.n,
            "set_name": body.set_name,
            "scope": body.scope,
        },
        "evaluation",
    )


class HandlerBody(BaseModel):
    handler_id: str


class RejectBody(BaseModel):
    handler_id: str
    reason: str


@app.post("/rounds", operation_id="start_round", status_code=202)
def start_round(body: HandlerBody) -> dict[str, str]:
    """Accept a round, then open it and run it in the background."""
    if not _claim_turn("round"):
        raise HTTPException(status_code=409, detail=_busy_detail())
    threading.Thread(target=_round, args=(body.handler_id,), daemon=True).start()
    return {"status": "accepted"}


@app.post(
    "/rounds/{round_id}/approve", operation_id="approve_proposal", status_code=202
)
def approve_proposal(round_id: str, body: HandlerBody) -> dict[str, str]:
    """Accept an approval. A dispatch or evaluation already running is refused."""
    if not _claim_turn("round"):
        raise HTTPException(status_code=409, detail=_busy_detail())
    threading.Thread(
        target=_resume, args=(round_id, body.handler_id, "approve", ""), daemon=True
    ).start()
    return {"status": "accepted"}


@app.post("/rounds/{round_id}/reject", operation_id="reject_proposal", status_code=202)
def reject_proposal(round_id: str, body: RejectBody) -> dict[str, str]:
    """Accept a rejection and its reason."""
    if not _claim_turn("round"):
        raise HTTPException(status_code=409, detail=_busy_detail())
    threading.Thread(
        target=_resume,
        args=(round_id, body.handler_id, "reject", body.reason),
        daemon=True,
    ).start()
    return {"status": "accepted"}


@app.post("/rounds/{round_id}/stop", operation_id="stop_round", status_code=202)
def stop_round_work(round_id: str) -> dict[str, str]:
    """Let go of a round once the work in hand ends."""
    del round_id
    return {"status": "accepted"}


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
