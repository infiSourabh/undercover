"""Model cost and the time an agent spends working a claim."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, func, insert, select

from backend.actions import _claim_row
from backend.db import claim_time, model_usage


def record_usage(engine: Engine, claim_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Store the tokens and cost of one model reply."""
    with engine.begin() as conn:
        _claim_row(conn, claim_id)
        conn.execute(
            insert(model_usage).values(
                claim_id=claim_id,
                run_id=_run(str(body["run_id"])),
                prompt_tokens=body["prompt_tokens"],
                completion_tokens=body["completion_tokens"],
                cost=body["cost"],
            )
        )
    return {"claim_id": claim_id, "cost": body["cost"]}


def record_time(engine: Engine, claim_id: str, run_id: str, seconds: float) -> dict:
    """Store one stretch of working time. A wait for sign-off is not included."""
    with engine.begin() as conn:
        _claim_row(conn, claim_id)
        conn.execute(
            insert(claim_time).values(
                claim_id=claim_id, run_id=_run(run_id), seconds=seconds
            )
        )
    return {"claim_id": claim_id, "seconds": seconds}


def usage_rows(engine: Engine, claim_id: str) -> list[dict[str, Any]]:
    """Return the model replies recorded for a claim, oldest first."""
    with engine.connect() as conn:
        rows = conn.execute(
            select(model_usage)
            .where(model_usage.c.claim_id == claim_id)
            .order_by(model_usage.c.id)
        )
        return [
            {
                "run_id": row.run_id,
                "prompt_tokens": row.prompt_tokens,
                "completion_tokens": row.completion_tokens,
                "cost": row.cost,
            }
            for row in rows
        ]


def usage_total(engine: Engine, run_id: str) -> float:
    """Return the model cost recorded for a run. An empty run id is no run."""
    clause = (
        model_usage.c.run_id.is_(None)
        if run_id == ""
        else model_usage.c.run_id == run_id
    )
    with engine.connect() as conn:
        total = conn.execute(
            select(func.sum(model_usage.c.cost)).where(clause)
        ).scalar()
    return float(total or 0)


def time_total(engine: Engine, run_id: str) -> float:
    """Return the working seconds recorded for a run. An empty run id is no run."""
    clause = (
        claim_time.c.run_id.is_(None) if run_id == "" else claim_time.c.run_id == run_id
    )
    with engine.connect() as conn:
        total = conn.execute(
            select(func.sum(claim_time.c.seconds)).where(clause)
        ).scalar()
    return float(total or 0)


def time_segments(engine: Engine, claim_id: str) -> list[float]:
    """Return the working segments for a claim, oldest first."""
    with engine.connect() as conn:
        rows = conn.execute(
            select(claim_time.c.seconds)
            .where(claim_time.c.claim_id == claim_id)
            .order_by(claim_time.c.id)
        )
        return [float(row.seconds) for row in rows]


def _run(run_id: str) -> str | None:
    return run_id or None
