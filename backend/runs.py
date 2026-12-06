"""Dispatches, evaluations, and releasing a claim that was not decided."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, Engine, and_, delete, func, insert, select, update

from backend.actions import StoreError, _claim_row, now
from backend.db import (
    claim_failures,
    claim_time,
    claims,
    decisions,
    handler_decisions,
    held_claims,
    run_claims,
    runs,
    settings,
)
from backend.score import summarize
from backend.store import get_claim
from backend.usage import time_total, usage_total

QUEUE_STATUSES = ("in_progress", "waiting")


def create_run(engine: Engine, body: dict[str, Any]) -> dict[str, Any]:
    """Store a dispatch or an evaluation. An evaluation copies its own claims."""
    run_id = str(uuid.uuid4())
    with engine.begin() as conn:
        version = conn.execute(select(settings.c.configuration_version)).scalar_one()
        conn.execute(
            insert(runs).values(
                run_id=run_id,
                kind=body["kind"],
                n=body["n"],
                set_name=body["set_name"],
                scope=body["scope"],
                model=body["model"],
                reasoning=body["reasoning"],
                configuration_version=int(version),
                status="running",
                started_at=now(),
            )
        )
        if body["kind"] == "evaluation":
            _take(conn, run_id, _copies(conn, body["set_name"], body["scope"]))
    return _saved_run(engine, run_id)


def list_run_claims(engine: Engine, run_id: str) -> list[dict[str, str]]:
    """Return the claims a run should work. A dispatch skips copies."""
    with engine.connect() as conn:
        run = _require_run(conn, run_id)
        if run.kind == "evaluation":
            rows = conn.execute(
                select(claims.c.claim_id, claims.c.status)
                .join(run_claims, run_claims.c.claim_id == claims.c.claim_id)
                .where(run_claims.c.run_id == run_id)
                .order_by(run_claims.c.position)
            )
        else:
            rows = conn.execute(
                select(claims.c.claim_id, claims.c.status)
                .where(claims.c.in_queue.is_(True))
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


def get_evaluation(engine: Engine, run_id: str) -> dict[str, Any]:
    """Score one evaluation from its copies, the answer key and the usage rows."""
    with engine.connect() as conn:
        saved = _run(conn, run_id)
        if saved["kind"] != "evaluation":
            raise StoreError(404, "No evaluation with that id.")
        rows = _evaluation_rows(conn, run_id, saved["set_name"])
        by_claim = _claim_seconds(conn, run_id)
    end = saved["finished_at"] or now()
    return {
        **saved,
        **summarize(
            rows,
            usage_total(engine, run_id),
            _mean_seconds(rows, by_claim),
            _seconds(saved["started_at"], end),
        ),
    }


def list_evaluations(engine: Engine) -> list[dict[str, Any]]:
    """Return evaluations, newest first, each with its measures."""
    with engine.connect() as conn:
        ids = conn.execute(
            select(runs.c.run_id)
            .where(runs.c.kind == "evaluation")
            .order_by(runs.c.id.desc())
        ).scalars()
        run_ids = list(ids)
    return [get_evaluation(engine, run_id) for run_id in run_ids]


def _copies(conn: Connection, set_name: str, scope: str) -> list[str]:
    ids = []
    for source in _sources(conn, set_name, scope):
        new_id = "EV-" + uuid.uuid4().hex[:8]
        conn.execute(insert(claims).values(_copy_values(source, new_id)))
        ids.append(new_id)
    return ids


def _sources(conn: Connection, set_name: str, scope: str) -> list[Any]:
    if set_name == "held_out":
        query = select(held_claims).order_by(
            held_claims.c.submitted_on, held_claims.c.claim_id
        )
        if scope == "tiny":
            query = query.where(held_claims.c.tiny.is_(True))
        return list(conn.execute(query))
    query = (
        select(claims)
        .join(
            handler_decisions,
            and_(
                handler_decisions.c.claim_id == claims.c.claim_id,
                handler_decisions.c.set_name == "queue",
            ),
        )
        .where(claims.c.in_queue.is_(True))
        .where(claims.c.source_claim_id.is_(None))
        .order_by(claims.c.submitted_on, claims.c.claim_id)
    )
    if scope == "tiny":
        query = query.where(handler_decisions.c.tiny.is_(True))
    return list(conn.execute(query))


COPY_FIELDS = (
    "policy_id",
    "customer_id",
    "claim_type",
    "submitted_on",
    "incident_date",
    "incident_location",
    "summary",
    "story",
    "items",
    "amount_claimed",
    "documents",
)


def _copy_values(source: Any, new_id: str) -> dict[str, Any]:
    values = {field: source._mapping[field] for field in COPY_FIELDS}
    values.update(
        claim_id=new_id,
        source_claim_id=source.claim_id,
        in_queue=False,
        status="waiting",
        thread_id=None,
        attempts=0,
    )
    return values


def _take(conn: Connection, run_id: str, claim_ids: list[str]) -> None:
    if claim_ids:
        conn.execute(
            insert(run_claims),
            [
                {"run_id": run_id, "position": position, "claim_id": claim_id}
                for position, claim_id in enumerate(claim_ids)
            ],
        )


def _evaluation_rows(conn: Connection, run_id: str, set_name: str) -> list[dict]:
    rows = conn.execute(
        select(
            run_claims.c.claim_id,
            claims.c.source_claim_id,
            claims.c.status,
            decisions.c.outcome,
            decisions.c.payout,
            handler_decisions.c.outcome.label("handler_outcome"),
            handler_decisions.c.payout.label("handler_payout"),
        )
        .join(claims, claims.c.claim_id == run_claims.c.claim_id)
        .outerjoin(decisions, decisions.c.claim_id == claims.c.claim_id)
        .outerjoin(
            handler_decisions,
            and_(
                handler_decisions.c.claim_id == claims.c.source_claim_id,
                handler_decisions.c.set_name == set_name,
            ),
        )
        .where(run_claims.c.run_id == run_id)
        .order_by(run_claims.c.position)
    )
    return [dict(row._mapping) for row in rows]


def _claim_seconds(conn: Connection, run_id: str) -> dict[str, float]:
    rows = conn.execute(
        select(claim_time.c.claim_id, func.sum(claim_time.c.seconds))
        .where(claim_time.c.run_id == run_id)
        .group_by(claim_time.c.claim_id)
    )
    return {row[0]: float(row[1]) for row in rows}


def _mean_seconds(rows: list[dict], by_claim: dict[str, float]) -> float:
    if not rows:
        return 0.0
    return sum(by_claim.get(row["claim_id"], 0.0) for row in rows) / len(rows)


def _require_run(conn: Connection, run_id: str) -> Any:
    found = conn.execute(select(runs).where(runs.c.run_id == run_id)).first()
    if found is None:
        raise StoreError(404, f"Run {run_id} not found.")
    return found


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
        "configuration_version": run.configuration_version,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "claim_ids": [row.claim_id for row in taken],
    }
