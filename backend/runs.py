"""Queue runs, to-do lists, and releasing a claim that was not decided."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Connection, Engine, delete, insert, select, update

from backend.actions import StoreError, _claim_row
from backend.db import claim_failures, claims, decisions, runs, todos
from backend.store import get_claim

TODO_STATUSES = {"todo", "in_progress", "done", "left_for_handler"}


def create_run(engine: Engine, max_claims: int) -> dict[str, Any]:
    """Store a run. This does not start the agent."""
    run_id = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(insert(runs).values(run_id=run_id, max_claims=max_claims))
    return _saved_run(engine, run_id)


def current_run(engine: Engine) -> dict[str, Any]:
    """Return the latest run."""
    with engine.connect() as conn:
        run_id = conn.execute(
            select(runs.c.run_id).order_by(runs.c.id.desc()).limit(1)
        ).scalar()
        if run_id is None:
            raise StoreError(404, "No run yet.")
        return _run(conn, run_id)


def put_todos(
    engine: Engine, run_id: str, items: list[dict[str, str]]
) -> dict[str, Any]:
    """Replace the to-do list for a run."""
    with engine.begin() as conn:
        _require_run(conn, run_id)
        seen: set[str] = set()
        for item in items:
            claim_id = item["claim_id"]
            if item["status"] not in TODO_STATUSES:
                raise StoreError(409, f"Status {item['status']} is not a to-do status.")
            if claim_id in seen:
                raise StoreError(409, f"Claim {claim_id} is already on the list.")
            seen.add(claim_id)
            found = conn.execute(
                select(claims.c.claim_id).where(claims.c.claim_id == claim_id)
            ).first()
            if found is None:
                raise StoreError(409, f"Claim {claim_id} not found.")
        conn.execute(delete(todos).where(todos.c.run_id == run_id))
        if items:
            conn.execute(
                insert(todos),
                [
                    {
                        "run_id": run_id,
                        "position": position,
                        "claim_id": item["claim_id"],
                        "status": item["status"],
                    }
                    for position, item in enumerate(items)
                ],
            )
    return _saved_run(engine, run_id)


def put_summary(engine: Engine, run_id: str, summary: str) -> dict[str, Any]:
    """Store the handlers' summary for a run."""
    with engine.begin() as conn:
        _require_run(conn, run_id)
        conn.execute(
            update(runs).where(runs.c.run_id == run_id).values(summary=summary)
        )
    return _saved_run(engine, run_id)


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
    items = conn.execute(
        select(todos.c.claim_id, todos.c.status)
        .where(todos.c.run_id == run_id)
        .order_by(todos.c.position)
    )
    return {
        "run_id": run.run_id,
        "max_claims": run.max_claims,
        "summary": run.summary,
        "items": [{"claim_id": row.claim_id, "status": row.status} for row in items],
    }
