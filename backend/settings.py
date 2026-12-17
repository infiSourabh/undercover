"""Settings a senior handler can change, and the models the claim agent may use."""

from __future__ import annotations

import json
import os
from typing import Any

from sqlalchemy import Engine, insert, select, update

from backend.actions import now
from backend.db import DATA_DIR, settings, settings_changes

FIELDS = (
    "approval_limit",
    "accuracy_floor",
    "grade_floor",
    "noise_accuracy",
    "noise_grade",
    "noise_cost",
    "noise_time",
    "tolerance_accuracy",
    "tolerance_grade",
    "tolerance_cost",
    "tolerance_time",
    "spending_limit",
    "agents_at_once",
)


COPILOT_MODEL = "openai/gpt-6-luna"
COPILOT_REASONING = "low"


def copilot_model() -> dict[str, str]:
    """The Copilot's model. MODEL_NAME replaces it and uses default reasoning."""
    name = os.getenv("MODEL_NAME")
    if name:
        return {"model": name, "reasoning_effort": "default"}
    return {"model": COPILOT_MODEL, "reasoning_effort": COPILOT_REASONING}


def models_allowed() -> list[dict[str, Any]]:
    """The models a change may use. MODEL_NAME replaces the list with that one model."""
    name = os.getenv("MODEL_NAME")
    if name:
        return [
            {
                "model": name,
                "reasoning_efforts": ["default"],
                "input_per_million": 0,
                "output_per_million": 0,
            }
        ]
    text = (DATA_DIR / "models.json").read_text(encoding="utf-8")
    loaded: list[dict[str, Any]] = json.loads(text)
    return loaded


def read_settings(engine: Engine) -> dict[str, Any]:
    """Return the settings, the current versions and the models allowed."""
    with engine.connect() as conn:
        row = conn.execute(select(settings)).one()
    body: dict[str, Any] = {name: getattr(row, name) for name in FIELDS}
    body["configuration_version"] = row.configuration_version
    body["recipe_version"] = row.recipe_version
    body["models"] = models_allowed()
    return body


def save_settings(
    engine: Engine, handler_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """Store a handler's change and who made it."""
    values = {name: body[name] for name in FIELDS}
    with engine.begin() as conn:
        conn.execute(update(settings).values(**values))
        conn.execute(
            insert(settings_changes).values(
                handler_id=handler_id,
                changed_at=now(),
                approval_limit=body["approval_limit"],
            )
        )
    return read_settings(engine)
