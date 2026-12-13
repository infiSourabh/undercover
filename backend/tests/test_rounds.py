"""Rounds, the keep-or-roll-back rule, and what the improver is allowed to see."""

import pytest
from sqlalchemy import func, insert, select

from backend.db import (
    claims,
    decisions,
    grades,
    handler_decisions,
    model_usage,
    round_runs,
    run_claims,
    runs,
)
from backend.rule import keep_or_roll_back
from conftest import MARCUS

OLD = {
    "accuracy": 0.80,
    "grade": 2.00,
    "cost_per_claim": 0.010,
    "seconds_per_claim": 10,
}
FLOORS = {"accuracy": 0.60, "grade": 1.0}
NOISE = {
    "accuracy": 0.10,
    "grade": 0.15,
    "cost_per_claim": 0.15,
    "seconds_per_claim": 0.15,
}
TOLERANCE = {
    "accuracy": 0.10,
    "grade": 0.15,
    "cost_per_claim": 1.0,
    "seconds_per_claim": 0.25,
}
RECORD = {
    "stage": "The improver is working",
    "done": 0,
    "of": 0,
    "tool": "",
    "instructions": "",
    "model": "",
    "reasoning_effort": "",
    "recipe": "",
    "reason": "",
}


def _new(**scores):
    return {**OLD, **scores}


def _judge(new):
    return keep_or_roll_back(new, OLD, FLOORS, NOISE, TOLERANCE)


def test_the_keep_or_roll_back_cases():
    kept, why = _judge(_new(accuracy=0.92, cost_per_claim=0.012, seconds_per_claim=12))
    assert kept is True
    assert why == "accuracy improved"
    rolled, why = _judge(
        _new(accuracy=0.84, grade=2.10, cost_per_claim=0.009, seconds_per_claim=9)
    )
    assert rolled is False
    assert why == "no score improved by more than the noise"
    rolled, why = _judge(
        _new(accuracy=0.92, cost_per_claim=0.012, seconds_per_claim=13)
    )
    assert rolled is False
    assert why == "seconds_per_claim got worse"
    rolled, why = _judge(_new(accuracy=0.50))
    assert rolled is False
    assert why == "it missed the objectives on accuracy"
    rolled, why = _judge({**OLD, "grade": None})
    assert rolled is False
    assert why == "it has no grade"


def _open(client) -> str:
    return client.post("/api/rounds/record", json={"thread_id": "round"}).json()[
        "round_id"
    ]


def _verdict(
    client, round_id: str, new: dict, *, version: int = 1, missing: bool = False
):
    return client.post(
        f"/api/rounds/{round_id}/verdict",
        json={
            "version": version,
            "kept": False,
            "why": "",
            "accuracy": new["accuracy"],
            "grade": 0 if missing else new["grade"],
            "cost_per_claim": new["cost_per_claim"],
            "seconds_per_claim": new["seconds_per_claim"],
            "before_accuracy": OLD["accuracy"],
            "before_grade": OLD["grade"],
            "before_cost_per_claim": OLD["cost_per_claim"],
            "before_seconds_per_claim": OLD["seconds_per_claim"],
            "grade_missing": missing,
        },
    )


def test_a_verdict_uses_the_floors_from_the_start(client):
    round_id = _open(client)
    current = client.get("/api/settings").json()
    current["accuracy_floor"] = 0.99
    assert client.put("/api/settings", json=_settings(current)).status_code == 200
    saved = client.post(
        "/api/configurations",
        json={
            "instructions": "Shorter.",
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
            "reason": "Try it.",
            "handler_id": "HND-01",
        },
    ).json()
    verdict = _verdict(
        client,
        round_id,
        _new(accuracy=0.92, cost_per_claim=0.012, seconds_per_claim=12),
        version=saved["version"],
    )
    assert verdict.status_code == 200
    assert verdict.json()["verdict"] == "Kept"
    assert (
        client.get("/api/settings").json()["configuration_version"] == saved["version"]
    )


def test_stopping_before_the_verdict_leaves_version_1(client):
    round_id = _open(client)
    stopped = client.post(f"/api/rounds/{round_id}/stop")
    assert stopped.json()["stage"] == "Stopped before the verdict"
    assert client.get("/api/settings").json()["configuration_version"] == 1
    refused = client.post(f"/api/rounds/{round_id}/record", json=RECORD)
    assert refused.status_code == 409


def test_stopping_after_a_kept_verdict_leaves_the_new_version(client):
    round_id = _open(client)
    saved = client.post(
        "/api/configurations",
        json={
            "instructions": "Shorter.",
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
            "reason": "Try it.",
            "handler_id": "HND-01",
        },
    ).json()
    verdict = _verdict(
        client,
        round_id,
        _new(accuracy=0.92, cost_per_claim=0.012, seconds_per_claim=12),
        version=saved["version"],
    )
    assert verdict.json()["verdict"] == "Kept"
    client.post(f"/api/rounds/{round_id}/stop")
    assert (
        client.get("/api/settings").json()["configuration_version"] == saved["version"]
    )


def test_version_scores_count_only_whole_set_round_runs(client, engine):
    round_id = _open(client)
    _scored(
        engine,
        {
            "round_id": round_id,
            "run_id": "held-a",
            "set_name": "held_out",
            "scope": "all",
            "counts": True,
            "accuracy": 0.80,
            "grade": 2.0,
        },
    )
    _scored(
        engine,
        {
            "round_id": round_id,
            "run_id": "held-b",
            "set_name": "held_out",
            "scope": "all",
            "counts": True,
            "accuracy": 0.90,
            "grade": 2.2,
        },
    )
    _scored(
        engine,
        {
            "round_id": round_id,
            "run_id": "tiny",
            "set_name": "held_out",
            "scope": "tiny",
            "counts": False,
            "accuracy": 0.10,
            "grade": 0.1,
        },
    )
    listed = client.get("/api/configurations").json()
    version = listed["versions"][0]
    assert version["accuracy"] == pytest.approx(0.85)
    assert version["grade"] == pytest.approx(2.1)


def test_the_report_leaves_out_the_held_out_claims(client, engine):
    round_id = _open(client)
    created = client.post(
        f"/api/rounds/{round_id}/evaluations",
        json={
            "version": 1,
            "set_name": "queue",
            "scope": "all",
            "model": "openai/gpt-6-luna",
            "reasoning": "low",
            "n": 25,
        },
    )
    assert created.status_code == 200
    copies = created.json()["claim_ids"]
    included, excluded = _mark(engine, created.json()["run_id"], copies)
    with engine.begin() as conn:
        conn.execute(
            round_runs.update()
            .where(round_runs.c.run_id == created.json()["run_id"])
            .values(accuracy=0.8, grade=2.0, cost_per_claim=0.01, seconds_per_claim=10)
        )
    report = client.get(f"/api/rounds/{round_id}/results").json()
    shown = {claim["claim_id"] for claim in report["claims"]}
    assert included in shown
    assert excluded not in shown
    assert any(
        claim["rationale"] == "because the receipt matches"
        for claim in report["claims"]
    )
    held = _held(engine)
    assert held["claim_id"] not in shown
    text = str(report)
    assert held["claim_id"] not in text
    assert held["reason"] not in text
    assert held["reference"] not in text
    queue = next(claim for claim in report["claims"] if claim["reason"])
    assert queue["rationale"] or queue["reason"]


def test_an_unaffordable_evaluation_creates_no_run(client, engine):
    round_id = _open(client)
    _priced(engine)
    client.post(
        f"/api/rounds/{round_id}/usage",
        json={"cost": 0.30},
    )
    client.post(
        "/api/configurations",
        json={
            "instructions": "Shorter.",
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
            "reason": "Try it.",
            "handler_id": "HND-01",
        },
    )
    before = _run_count(engine)
    refused = client.post(
        f"/api/rounds/{round_id}/evaluations",
        json={
            "version": 2,
            "set_name": "queue",
            "scope": "all",
            "model": "openai/gpt-6-luna",
            "reasoning": "low",
            "n": 25,
        },
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == (
        "Refused: the evaluation could cost about $0.25 "
        "and $0.20 of the spending limit is left."
    )
    assert _run_count(engine) == before
    assert client.get("/api/settings").json()["configuration_version"] == 1


def test_the_second_claim_stops_when_the_limit_is_spent(client, engine):
    round_id = _open(client)
    created = client.post(
        f"/api/rounds/{round_id}/evaluations",
        json={
            "version": 1,
            "set_name": "queue",
            "scope": "tiny",
            "model": "openai/gpt-6-luna",
            "reasoning": "low",
            "n": 5,
        },
    )
    run_id = created.json()["run_id"]
    first, second = created.json()["claim_ids"][:2]
    assert (
        client.post(
            f"/api/runs/{run_id}/start-claim", json={"claim_id": first}
        ).status_code
        == 200
    )
    client.post(f"/api/rounds/{round_id}/usage", json={"cost": 0.50})
    refused = client.post(f"/api/runs/{run_id}/start-claim", json={"claim_id": second})
    assert refused.status_code == 409
    assert client.get(f"/api/runs/{run_id}/claims").status_code == 200
    with engine.connect() as conn:
        status = conn.execute(
            select(runs.c.status).where(runs.c.run_id == run_id)
        ).scalar_one()
    assert status == "stopped"
    assert client.get(f"/api/rounds/{round_id}").json()["verdict"] == "Rolled back"
    assert client.get("/api/settings").json()["configuration_version"] == 1


def test_a_round_evaluation_uses_the_version_under_test(client):
    round_id = _open(client)
    saved = client.post(
        "/api/configurations",
        json={
            "instructions": "Shorter.",
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
            "reason": "Try it.",
            "handler_id": "HND-01",
        },
    ).json()
    created = client.post(
        f"/api/rounds/{round_id}/evaluations",
        json={
            "version": saved["version"],
            "set_name": "queue",
            "scope": "tiny",
            "model": "openai/gpt-6-luna",
            "reasoning": "low",
            "n": 5,
        },
    )
    assert created.json()["configuration_version"] == saved["version"]
    assert client.get("/api/settings").json()["configuration_version"] == 1


def test_marcus_cannot_start_a_round(client, token_for):
    client.headers["Authorization"] = f"Bearer {token_for(MARCUS)}"
    refused = client.post("/api/rounds")
    assert refused.status_code == 403


def _settings(body: dict) -> dict:
    keys = [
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
    ]
    return {key: body[key] for key in keys}


def _scored(engine, row: dict) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(round_runs).values(
                run_id=row["run_id"],
                round_id=row["round_id"],
                set_name=row["set_name"],
                scope=row["scope"],
                configuration_version=1,
                counts=row["counts"],
                accuracy=row["accuracy"],
                grade=row["grade"],
                cost_per_claim=0.01,
                seconds_per_claim=10,
            )
        )


def _priced(engine):
    with engine.begin() as conn:
        conn.execute(
            insert(runs).values(
                run_id="priced",
                kind="evaluation",
                n=1,
                set_name="queue",
                scope="tiny",
                model="openai/gpt-6-luna",
                reasoning="low",
                configuration_version=1,
                status="finished",
                started_at="2026-01-01T00:00:00+00:00",
                finished_at="2026-01-01T00:00:01+00:00",
                judge_cost=0,
            )
        )
        conn.execute(
            insert(model_usage).values(
                claim_id="CLM-1001",
                run_id="priced",
                prompt_tokens=1,
                completion_tokens=1,
                cost=0.01,
            )
        )
        conn.execute(
            insert(run_claims).values(run_id="priced", position=0, claim_id="CLM-1001")
        )


def _run_count(engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(runs)).scalar_one())


def _held(engine) -> dict:
    with engine.connect() as conn:
        rows = conn.execute(
            select(handler_decisions).where(handler_decisions.c.set_name == "held_out")
        ).all()
        queue_reasons = {
            row.reason
            for row in conn.execute(
                select(handler_decisions).where(handler_decisions.c.set_name == "queue")
            )
        }
        queue_refs = {
            row.reference
            for row in conn.execute(
                select(handler_decisions).where(handler_decisions.c.set_name == "queue")
            )
        }
    for row in rows:
        if row.reason not in queue_reasons and row.reference not in queue_refs:
            return {
                "claim_id": row.claim_id,
                "reason": row.reason,
                "reference": row.reference,
            }
    raise AssertionError("no held-out reason of its own")


def _mark(engine, run_id: str, copies: list[str]) -> tuple[str, str]:
    excluded = ""
    included = ""
    with engine.begin() as conn:
        for index, copy_id in enumerate(copies[:7]):
            source = conn.execute(
                select(claims.c.source_claim_id).where(claims.c.claim_id == copy_id)
            ).scalar_one()
            handler = conn.execute(
                select(handler_decisions).where(
                    handler_decisions.c.set_name == "queue",
                    handler_decisions.c.claim_id == source,
                )
            ).one()
            outcome = handler.outcome if index < 6 else "refer"
            if index >= 6 and handler.outcome == "refer":
                outcome = "approve"
            payout = float(handler.payout) if index < 6 else 0
            conn.execute(
                insert(decisions).values(
                    claim_id=copy_id,
                    outcome=outcome,
                    payout=payout,
                    explanation="because the receipt matches",
                    policy_section="3. Trip Delay",
                    approval_limit=1000,
                    decided_by="Test",
                    decided_at="2026-01-01T00:00:00+00:00",
                    manual_version="2026.2",
                )
            )
            if index == 0:
                included = source
            if index == 5:
                excluded = source
            if index < 6:
                conn.execute(
                    insert(grades).values(
                        run_id=run_id,
                        claim_id=copy_id,
                        score=0.1 * (index + 1),
                        letter="C",
                        same_grounds=0.9,
                        same_section=0.1,
                    )
                )
    return included, excluded
