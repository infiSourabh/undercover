"""Configuration versions and the settings a senior handler can change."""

from pathlib import Path

from sqlalchemy import select

from backend.db import configurations, recipes, settings_changes
from backend.store import CLAIM_INSTRUCTIONS_PATH
from backend.tests.test_decisions import APPROVE_1001

MARCUS = "marcus.oyelaran@undercover.example"
ROOT = Path(__file__).resolve().parents[2]


def _body(client, limit: float) -> dict:
    current = client.get("/api/settings").json()
    return {
        "approval_limit": limit,
        "accuracy_floor": current["accuracy_floor"],
        "grade_floor": current["grade_floor"],
        "noise_accuracy": current["noise_accuracy"],
        "noise_grade": current["noise_grade"],
        "noise_cost": current["noise_cost"],
        "noise_time": current["noise_time"],
        "tolerance_accuracy": current["tolerance_accuracy"],
        "tolerance_grade": current["tolerance_grade"],
        "tolerance_cost": current["tolerance_cost"],
        "tolerance_time": current["tolerance_time"],
        "spending_limit": current["spending_limit"],
        "agents_at_once": current["agents_at_once"],
    }


def test_version_1_is_the_claim_instructions(client):
    listed = client.get("/api/configurations").json()
    assert listed["current"] == 1
    version = listed["versions"][0]
    instructions = CLAIM_INSTRUCTIONS_PATH.read_text(encoding="utf-8")
    assert version["instructions"] == instructions
    assert version["model"] == "openai/gpt-6-luna"
    assert version["reasoning_effort"] == "low"
    assert version["diff"] == ""
    one = client.get("/api/configurations/1").json()
    assert set(one) == {"instructions", "model", "reasoning_effort"}
    assert one["instructions"] == instructions
    missing = client.get("/api/configurations/9")
    assert missing.status_code == 404


def test_settings_start_from_the_lab(client, engine):
    body = client.get("/api/settings").json()
    assert body["approval_limit"] == 1000
    assert body["accuracy_floor"] == 0.6
    assert body["grade_floor"] == 1.0
    assert body["noise_accuracy"] == 0.1
    assert body["noise_grade"] == 0.15
    assert body["noise_cost"] == 0.15
    assert body["noise_time"] == 0.15
    assert body["tolerance_accuracy"] == 0.1
    assert body["tolerance_grade"] == 0.15
    assert body["tolerance_cost"] == 1.0
    assert body["tolerance_time"] == 0.25
    assert body["spending_limit"] == 0.5
    assert body["agents_at_once"] == 25
    models = {row["model"]: row for row in body["models"]}
    assert models["openai/gpt-6-luna"]["input_per_million"] == 0.1
    assert models["openai/gpt-6-luna"]["output_per_million"] == 0.5
    assert models["google/gemini-3.5-flash-lite"]["output_per_million"] == 2.5
    assert models["deepseek/deepseek-v4.1-flash"]["input_per_million"] == 0.3
    with engine.connect() as conn:
        recipe = conn.execute(select(recipes.c.body)).scalar_one()
        stored = conn.execute(select(configurations.c.instructions)).scalar_one()
    assert recipe == (ROOT / "backend" / "recipe.md").read_text(encoding="utf-8")
    assert stored == CLAIM_INSTRUCTIONS_PATH.read_text(encoding="utf-8")


def test_a_run_stores_version_1(client):
    dispatch = client.post(
        "/api/runs",
        json={
            "kind": "dispatch",
            "n": 3,
            "set_name": "",
            "scope": "",
            "model": "openai/gpt-6-luna",
            "reasoning": "low",
        },
    )
    evaluation = client.post(
        "/api/runs",
        json={
            "kind": "evaluation",
            "n": 3,
            "set_name": "queue",
            "scope": "tiny",
            "model": "openai/gpt-6-luna",
            "reasoning": "low",
        },
    )
    assert dispatch.json()["configuration_version"] == 1
    run_id = evaluation.json()["run_id"]
    scored = client.get(f"/api/evaluations/{run_id}").json()
    assert scored["configuration_version"] == 1


def test_a_free_model_is_the_only_one_allowed(client, monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    models = client.get("/api/settings").json()["models"]
    assert models == [
        {
            "model": "openrouter/free",
            "reasoning_efforts": ["default"],
            "input_per_million": 0,
            "output_per_million": 0,
        }
    ]


def test_only_dana_can_change_the_limit(anon, client, token_for, engine):
    missing = anon.put("/api/settings", json=_body(client, 2000))
    assert missing.status_code == 401
    refused = anon.put(
        "/api/settings",
        json=_body(client, 2000),
        headers={"Authorization": f"Bearer {token_for(MARCUS)}"},
    )
    assert refused.status_code == 403
    assert client.get("/api/settings").json()["approval_limit"] == 1000
    saved = client.put("/api/settings", json=_body(client, 2000))
    assert saved.status_code == 200
    assert saved.json()["approval_limit"] == 2000
    with engine.connect() as conn:
        change = conn.execute(select(settings_changes)).one()
    assert change.handler_id == "HND-01"
    assert change.changed_at
    assert change.approval_limit == 2000


def test_a_new_limit_applies_to_the_next_decision(client):
    over = {**APPROVE_1001, "payout": 1500}
    first = client.post("/api/claims/CLM-1001/decision", json=over)
    assert first.json()["status"] == "waiting_for_sign_off"
    assert client.put("/api/settings", json=_body(client, 2000)).status_code == 200
    assert client.get("/api/claims/CLM-1001").json()["status"] == "waiting_for_sign_off"
    second = client.post("/api/claims/CLM-1003/decision", json=over)
    assert second.json()["status"] == "in_progress"
