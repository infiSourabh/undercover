"""Dispatches, evaluations, and releasing a claim that was not decided."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, Engine, delete, insert, select, update

from backend.actions import StoreError, _claim_row, now
from backend.db import claim_failures, claims, decisions, run_claims, runs
from backend.store import get_claim
from backend.usage import time_total, usage_total

QUEUE_STATUSES = ("in_progress", "waiting")


def create_run(engine: Engine, body: dict[str, Any]) -> dict[str, Any]:
    """Store a dispatch or an evaluation. This does not start the agent."""
    run_id = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(
            insert(runs).values(
                run_id=run_id,
                kind=body["kind"],
                n=body["n"],
                set_name=body["set_name"],
                scope=body["scope"],
                model=body["model"],
                reasoning=body["reasoning"],
                status="running",
                started_at=now(),
            )
        )
    return _saved_run(engine, run_id)


def list_run_claims(engine: Engine, run_id: str) -> list[dict[str, str]]:
    """Return the claims a dispatch should work, oldest submitted first."""
    with engine.connect() as conn:
        _require_run(conn, run_id)
        rows = conn.execute(
            select(claims.c.claim_id, claims.c.status)
            .where(claims.c.status.in_(QUEUE_STATUSES))
            .order_by(claims.c.submitted_on, claims.c.claim_id)
        )
    return [{"claim_id": row.claim_id, "status": row.status} for row in rows]


def add_run_claims(engine: Engine, run_id: str, claim_ids: list[str]) -> dict[str, Any]:
    """Store the claims a run took, in order."""
    with engine.begin() as conn:
        _require_run(conn, run_id)
        conn.execute(delete(run_claims).where(run_claims.c.run_id == run_id))
        if claim_ids:
            conn.execute(
                insert(run_claims),
                [
                    {"run_id": run_id, "position": position, "claim_id": claim_id}
                    for position, claim_id in enumerate(claim_ids)
                ],
            )
    return _saved_run(engine, run_id)


def finish_run(engine: Engine, run_id: str, status: str) -> dict[str, Any]:
    """Mark a run finished or stopped."""
    if status not in {"finished", "stopped"}:
        raise StoreError(409, "Status must be finished or stopped.")
    with engine.begin() as conn:
        _require_run(conn, run_id)
        conn.execute(
            update(runs)
            .where(runs.c.run_id == run_id)
            .values(status=status, finished_at=now())
        )
    return _saved_run(engine, run_id)


def stop_running(engine: Engine) -> dict[str, str]:
    """Mark every run that is still going as stopped."""
    with engine.begin() as conn:
        conn.execute(
            update(runs)
            .where(runs.c.status == "running")
            .values(status="stopped", finished_at=now())
        )
    return {"status": "stopped"}


def current_dispatch(engine: Engine) -> dict[str, Any]:
    """Return the latest dispatch, with its claims and the counted summary."""
    with engine.connect() as conn:
        run = conn.execute(
            select(runs.c.run_id)
            .where(runs.c.kind == "dispatch")
            .order_by(runs.c.id.desc())
        ).first()
        if run is None:
            raise StoreError(404, "No dispatch yet.")
        saved = _run(conn, run.run_id)
    saved["claims"] = _dispatch_claims(engine, saved["run_id"])
    saved["model_cost"] = usage_total(engine, saved["run_id"])
    saved["working_seconds"] = time_total(engine, saved["run_id"])
    end = saved["finished_at"] or now()
    saved["wall_clock_seconds"] = _seconds(saved["started_at"], end)
    if saved["status"] == "finished":
        saved.update(_summary(saved["claims"]))
    return saved


def release_claim(engine: Engine, claim_id: str, result: str) -> dict[str, Any]:
    """Send an undecided claim back to the queue, or leave it for a handler."""
    if result not in {"retry", "handler"}:
        raise StoreError(409, "Result must be retry or handler.")
    with engine.begin() as conn:
        _claim_row(conn, claim_id)
        decided = conn.execute(
            select(decisions.c.claim_id).where(decisions.c.claim_id == claim_id)
        ).first()
        if decided is not None:
            raise StoreError(409, "This claim already has a decision.")
        failures = _failures(conn, claim_id)
        if failures == 0:
            conn.execute(insert(claim_failures).values(claim_id=claim_id, failures=1))
        else:
            conn.execute(
                update(claim_failures)
                .where(claim_failures.c.claim_id == claim_id)
                .values(failures=failures + 1)
            )
        status = "waiting" if result == "retry" else "left_for_handler"
        conn.execute(
            update(claims).where(claims.c.claim_id == claim_id).values(status=status)
        )
    claim = get_claim(engine, claim_id)
    if claim is None:
        raise StoreError(404, f"Claim {claim_id} not found.")
    return claim


def failure_count(engine: Engine, claim_id: str) -> int:
    """Return how many times a claim has failed before a decision."""
    with engine.connect() as conn:
        return _failures(conn, claim_id)


def _failures(conn: Connection, claim_id: str) -> int:
    found = conn.execute(
        select(claim_failures.c.failures).where(claim_failures.c.claim_id == claim_id)
    ).scalar()
    return int(found or 0)


def _dispatch_claims(engine: Engine, run_id: str) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                run_claims.c.claim_id,
                claims.c.status,
                decisions.c.outcome,
                decisions.c.payout,
            )
            .join(claims, claims.c.claim_id == run_claims.c.claim_id)
            .outerjoin(decisions, decisions.c.claim_id == run_claims.c.claim_id)
            .where(run_claims.c.run_id == run_id)
            .order_by(run_claims.c.position)
        )
    return [
        {
            "claim_id": row.claim_id,
            "status": row.status,
            "outcome": row.outcome,
            "payout": row.payout,
        }
        for row in rows
    ]


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def count(outcome: str) -> int:
        return sum(
            1
            for row in rows
            if row["outcome"] == outcome and row["status"] == "decided"
        )

    return {
        "approved": count("approve"),
        "declined": count("decline"),
        "referred": count("refer"),
        "waiting_for_sign_off": [
            {"claim_id": row["claim_id"], "payout": row["payout"]}
            for row in rows
            if row["status"] == "waiting_for_sign_off"
        ],
        "left_for_handler": [
            row["claim_id"] for row in rows if row["status"] == "left_for_handler"
        ],
        "still_in_progress": [
            row["claim_id"] for row in rows if row["status"] == "in_progress"
        ],
    }


def _seconds(started_at: str, finished_at: str) -> int:
    started = datetime.fromisoformat(started_at)
    finished = datetime.fromisoformat(finished_at)
    return int((finished - started).total_seconds())


def _require_run(conn: Connection, run_id: str) -> None:
    found = conn.execute(select(runs.c.run_id).where(runs.c.run_id == run_id)).first()
    if found is None:
        raise StoreError(404, f"Run {run_id} not found.")


def _saved_run(engine: Engine, run_id: str) -> dict[str, Any]:
    with engine.connect() as conn:
        return _run(conn, run_id)


def _run(conn: Connection, run_id: str) -> dict[str, Any]:
    run = conn.execute(select(runs).where(runs.c.run_id == run_id)).first()
    if run is None:
        raise StoreError(404, f"Run {run_id} not found.")
    taken = conn.execute(
        select(run_claims.c.claim_id)
        .where(run_claims.c.run_id == run_id)
        .order_by(run_claims.c.position)
    )
    return {
        "run_id": run.run_id,
        "kind": run.kind,
        "n": run.n,
        "set_name": run.set_name,
        "scope": run.scope,
        "model": run.model,
        "reasoning": run.reasoning,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "claim_ids": [row.claim_id for row in taken],
    }
