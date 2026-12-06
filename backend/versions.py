"""Configuration versions. The claim agent reads one version, never the scores."""

from __future__ import annotations

import difflib
from typing import Any

from sqlalchemy import Engine, select

from backend.db import configurations, settings
from backend.rounds import version_scores


def list_configurations(engine: Engine) -> dict[str, Any]:
    """Return the current version and every version, with each diff."""
    with engine.connect() as conn:
        current = conn.execute(select(settings.c.configuration_version)).scalar_one()
        rows = conn.execute(
            select(configurations).order_by(configurations.c.version)
        ).all()
    scores = version_scores(engine)
    versions: list[dict[str, Any]] = []
    previous = ""
    for row in rows:
        versions.append(_version(row, _diff(previous, row.instructions), scores))
        previous = row.instructions
    return {"current": int(current), "versions": versions}


def get_configuration(engine: Engine, version: int) -> dict[str, str] | None:
    """Return one version's instructions, model and reasoning effort."""
    with engine.connect() as conn:
        row = conn.execute(
            select(configurations).where(configurations.c.version == version)
        ).first()
    if row is None:
        return None
    return {
        "instructions": row.instructions,
        "model": row.model,
        "reasoning_effort": row.reasoning_effort,
    }


def _version(row: Any, diff: str, scores: dict[int, dict[str, Any]]) -> dict[str, Any]:
    held = scores.get(row.version, {})
    return {
        "version": row.version,
        "instructions": row.instructions,
        "model": row.model,
        "reasoning_effort": row.reasoning_effort,
        "reason": row.reason,
        "proposed_by": row.proposed_by,
        "approved_by": row.approved_by,
        "created_at": row.created_at,
        "diff": diff,
        "accuracy": held.get("accuracy"),
        "grade": held.get("grade"),
        "cost_per_claim": held.get("cost_per_claim"),
        "seconds_per_claim": held.get("seconds_per_claim"),
    }


def _diff(before: str, after: str) -> str:
    if not before:
        return ""
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile="before",
            tofile="after",
        )
    )
