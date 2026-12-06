"""The agent's service: one claim, a dispatch, or an evaluation."""

from __future__ import annotations

import logging
import os
import threading
from collections import defaultdict
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from agent import dispatcher, graph, tools

logger = logging.getLogger(__name__)
_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)
_gate = threading.Lock()
_turn = {"running": False}


class DispatchBody(BaseModel):
    n: int = Field(ge=1, le=25)


class EvaluationBody(BaseModel):
    n: int = Field(ge=1, le=25)
    set_name: Literal["queue", "held_out"]
    scope: Literal["all", "tiny"]


@asynccontextmanager
async def _lifespan(_app: FastAPI):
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


def _claim_turn() -> bool:
    with _gate:
        if _turn["running"]:
            return False
        _turn["running"] = True
        return True


def _release_turn() -> None:
    with _gate:
        _turn["running"] = False


def _model_name() -> str:
    return os.getenv("MODEL_NAME") or tools.DEFAULT_MODEL


def _reasoning() -> str:
    return "default" if os.getenv("MODEL_NAME") else "low"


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


def _start_run(body: dict[str, Any]) -> dict[str, str]:
    if not _claim_turn():
        raise HTTPException(status_code=409, detail="A run is already going.")
    threading.Thread(target=_run, kwargs=body, daemon=True).start()
    return {"status": "accepted"}


def _work(claim_id: str) -> None:
    with _locks[claim_id]:
        print(graph.work(claim_id)[0], flush=True)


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
    """Carry on a claim's thread after a handler's sign-off."""
    return _start(claim_id)


@app.post("/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(body: DispatchBody) -> dict[str, str]:
    """Accept a dispatch, then create it and work it in the background."""
    return _start_run({"kind": "dispatch", "n": body.n, "set_name": "", "scope": ""})


@app.post("/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(body: EvaluationBody) -> dict[str, str]:
    """Accept an evaluation, then create it and work it in the background."""
    return _start_run(
        {
            "kind": "evaluation",
            "n": body.n,
            "set_name": body.set_name,
            "scope": body.scope,
        }
    )
