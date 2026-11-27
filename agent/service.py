"""The agent's service: it works a claim, or carries one on after a sign-off."""

from __future__ import annotations

import threading
from collections import defaultdict

from fastapi import FastAPI

from agent import graph

app = FastAPI(title="UnderCover Agent")
_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)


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
