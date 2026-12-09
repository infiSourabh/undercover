"""The improver's backend client. The claim agent's tools do not use this module."""

from __future__ import annotations

import contextvars
import os
from typing import Any

import httpx

from agent import dispatcher
from agent.tools import run_tag

BACKEND_URL = "http://localhost:8000"


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    headers = {}
    key = os.getenv("UNDERCOVER_API_KEY", "")
    if key:
        headers["X-API-Key"] = key
    return httpx.Client(base_url=BACKEND_URL, timeout=60, headers=headers)


def results(round_id: str) -> dict[str, Any]:
    """Read the report the improver is allowed to see."""
    with backend() as client:
        response = client.get(f"/api/rounds/{round_id}/results")
        response.raise_for_status()
    body: dict[str, Any] = response.json()
    return body


def configurations() -> dict[str, Any]:
    """Read every version, including the held-out scores."""
    with backend() as client:
        response = client.get("/api/configurations")
        response.raise_for_status()
    body: dict[str, Any] = response.json()
    return body


def recipe() -> str:
    """Read the current recipe."""
    with backend() as client:
        response = client.get("/api/recipes/current")
        response.raise_for_status()
    return str(response.json()["recipe"])


def allowed(model: str, effort: str) -> bool:
    """A proposal outside the models allowed never reaches a handler."""
    with backend() as client:
        response = client.get("/api/settings")
        response.raise_for_status()
    for row in response.json()["models"]:
        if row["model"] == model and effort in row["reasoning_efforts"]:
            return True
    return False


def save_configuration(body: dict[str, str]) -> dict[str, Any]:
    """Save a version. It stays off the current version until a verdict keeps it."""
    with backend() as client:
        response = client.post("/api/configurations", json=body)
        response.raise_for_status()
    saved: dict[str, Any] = response.json()
    return saved


def save_recipe(body: dict[str, str]) -> dict[str, Any]:
    """Save a recipe once a handler has approved it."""
    with backend() as client:
        response = client.post("/api/recipes", json=body)
        response.raise_for_status()
    saved: dict[str, Any] = response.json()
    return saved


def record(round_id: str, body: dict[str, Any]) -> None:
    """Tell the backend where the round has got to."""
    with backend() as client:
        response = client.post(f"/api/rounds/{round_id}/record", json=body)
        response.raise_for_status()


def run_evaluation(round_id: str) -> str:
    """Run the new version on both sets, or refuse when the limit cannot cover it."""
    listed = configurations()
    current = int(listed["current"])
    version = max(int(row["version"]) for row in listed["versions"])
    if version == current:
        return "There's no new version to evaluate. Propose a change first."
    model = next(row for row in listed["versions"] if row["version"] == version)
    for set_name in ("queue", "held_out", "held_out"):
        refused = _one(round_id, version, set_name, str(model["model"]))
        if refused:
            return refused
    return _verdict(round_id, version, current)


def _one(round_id: str, version: int, set_name: str, model: str) -> str:
    body = {
        "version": version,
        "set_name": set_name,
        "scope": "all",
        "model": model,
        "reasoning": "low",
        "n": 25,
    }
    with backend() as client:
        created = client.post(f"/api/rounds/{round_id}/evaluations", json=body)
        if created.status_code == httpx.codes.CONFLICT:
            return str(created.json()["detail"])
        created.raise_for_status()
        run_id = str(created.json()["run_id"])
        agents = int(created.json().get("n", 25))
    contextvars.Context().run(_dispatch, run_id, agents, round_id)
    with backend() as client:
        client.post(
            f"/api/runs/{run_id}/finish", json={"status": "finished"}
        ).raise_for_status()
    return ""


def _dispatch(run_id: str, agents: int, round_id: str) -> None:
    run_tag.set(round_id)
    dispatcher.dispatch(run_id, agents, [])


def _verdict(round_id: str, version: int, current: int) -> str:
    listed = configurations()
    by_version = {int(row["version"]): row for row in listed["versions"]}
    before = by_version[current]
    after = by_version[version]
    missing = after.get("grade") is None
    body = {
        "version": version,
        "kept": False,
        "why": "",
        "accuracy": after.get("accuracy") or 0,
        "grade": 0 if missing else after["grade"],
        "cost_per_claim": after.get("cost_per_claim") or 0,
        "seconds_per_claim": after.get("seconds_per_claim") or 0,
        "before_accuracy": before.get("accuracy") or 0,
        "before_grade": before.get("grade") or 0,
        "before_cost_per_claim": before.get("cost_per_claim") or 0,
        "before_seconds_per_claim": before.get("seconds_per_claim") or 0,
        "grade_missing": missing,
    }
    with backend() as client:
        response = client.post(f"/api/rounds/{round_id}/verdict", json=body)
        response.raise_for_status()
    saved = response.json()
    return f"{saved['verdict']} version {version}: {saved['why']}."
