"""The judge grades a finished evaluation and stays off the claim routes."""

import time
from types import SimpleNamespace

from sqlalchemy import select

from backend import judge
from backend.db import claims, decisions, handler_decisions, run_claims, runs
from backend.usage import record_usage

NOTE = {
    "outcome": "approve",
    "payout": 10,
    "policy_section": "3. Trip Delay",
    "approval_limit": 1000,
}
SCORED = {
    "score": 2.0,
    "letter": "B",
    "same_grounds": 1.0,
    "same_section": 1.0,
    "cost": 0.0,
}


def _response(score, probabilities, grounds=0.8, section=0.4, cost=0.01):
    return SimpleNamespace(
        answers={
            "grade": SimpleNamespace(score=score, probabilities=probabilities),
            "same_grounds": SimpleNamespace(noul=grounds),
            "same_section": SimpleNamespace(noul=section),
        },
        usage=SimpleNamespace(cost=cost),
    )


def _keys(value):
    found = set()
    if isinstance(value, dict):
        found.update(value)
        for item in value.values():
            found.update(_keys(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_keys(item))
    return found


def _run_with(engine, explanations: list[str | None]) -> str:
    run_id = f"g{abs(hash(tuple(explanations))) % 100000}"
    with engine.begin() as conn:
        source = conn.execute(
            select(claims).where(claims.c.claim_id == "CLM-1001")
        ).one()
        conn.execute(
            runs.insert().values(
                run_id=run_id,
                kind="evaluation",
                n=len(explanations),
                set_name="queue",
                scope="tiny",
                model="openai/gpt-6-luna",
                reasoning="low",
                configuration_version=1,
                status="running",
                started_at="2026-12-06T00:00:00+00:00",
            )
        )
        for index, explanation in enumerate(explanations):
            copy_id = f"{run_id}-{index}"
            values = {
                column.name: source._mapping[column.name] for column in claims.columns
            }
            values.update(
                claim_id=copy_id,
                source_claim_id="CLM-1001",
                in_queue=False,
                status="waiting",
                thread_id=None,
                attempts=0,
            )
            conn.execute(claims.insert().values(**values))
            conn.execute(
                run_claims.insert().values(
                    run_id=run_id, position=index, claim_id=copy_id
                )
            )
            if explanation is not None:
                conn.execute(
                    decisions.insert().values(
                        claim_id=copy_id, explanation=explanation, **NOTE
                    )
                )
    return run_id


def test_the_letter_follows_the_probabilities():
    high_a = judge.read_response(
        _response(1.2, {"0": 0.1, "1": 0.1, "2": 0.2, "3": 0.6})
    )
    high_f = judge.read_response(
        _response(2.6, {"0": 0.7, "1": 0.1, "2": 0.1, "3": 0.1})
    )
    assert high_a is not None
    assert high_a["letter"] == "A"
    assert high_a["score"] == 1.2
    assert high_f is not None
    assert high_f["letter"] == "F"


def test_finish_stores_the_letter(client, engine, monkeypatch):
    def fake(server, state):
        del server
        if state["agent"]["rationale"] == "worse":
            return judge.read_response(
                _response(2.6, {"0": 0.7, "1": 0.1, "2": 0.1, "3": 0.1})
            )
        return judge.read_response(
            _response(1.2, {"0": 0.1, "1": 0.1, "2": 0.2, "3": 0.6})
        )

    monkeypatch.setattr("backend.runs.grade", fake)
    run_id = _run_with(engine, ["clear", "worse"])
    finished = client.post(f"/api/runs/{run_id}/finish", json={"status": "finished"})
    assert finished.status_code == 200
    letters = {
        claim["letter"]
        for claim in client.get(f"/api/evaluations/{run_id}").json()["claims"]
    }
    assert letters == {"A", "F"}


def test_an_undecided_claim_is_an_f_without_asking(client, engine, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "backend.runs.grade", lambda server, state: calls.append(state) or None
    )
    run_id = _run_with(engine, [None])
    client.post(f"/api/runs/{run_id}/finish", json={"status": "finished"})
    body = client.get(f"/api/evaluations/{run_id}").json()
    assert calls == []
    assert body["claims"][0]["letter"] == "F"
    assert body["grade"] == 0


def test_an_ungraded_claim_is_left_out_of_the_average(client, engine, monkeypatch):
    def fake(server, state):
        del server
        if state["agent"]["rationale"] == "skip":
            return None
        return SCORED

    monkeypatch.setattr("backend.runs.grade", fake)
    run_id = _run_with(engine, ["graded", "skip"])
    client.post(f"/api/runs/{run_id}/finish", json={"status": "finished"})
    body = client.get(f"/api/evaluations/{run_id}").json()
    assert body["grade"] == 2
    letters = [claim["letter"] for claim in body["claims"]]
    assert letters == ["B", None]


def test_the_judge_cost_is_separate_from_the_model_cost(client, engine, monkeypatch):
    monkeypatch.setattr(
        "backend.runs.grade",
        lambda server, state: {
            "score": 2.0,
            "letter": "B",
            "same_grounds": 0.8,
            "same_section": 0.2,
            "cost": 0.05,
        },
    )
    run_id = _run_with(engine, ["graded"])
    record_usage(
        engine,
        f"{run_id}-0",
        {
            "run_id": run_id,
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "cost": 0.30,
        },
    )
    client.post(f"/api/runs/{run_id}/finish", json={"status": "finished"})
    body = client.get(f"/api/evaluations/{run_id}").json()
    assert body["model_cost_per_claim"] == 0.30
    assert body["judge_cost"] == 0.05


def test_a_named_model_skips_the_judge(client, engine, monkeypatch):
    calls = []
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    monkeypatch.setattr(
        "backend.runs.grade", lambda server, state: calls.append(state) or None
    )
    run_id = _run_with(engine, ["graded", None])
    client.post(f"/api/runs/{run_id}/finish", json={"status": "finished"})
    body = client.get(f"/api/evaluations/{run_id}").json()
    assert calls == []
    assert body["grade"] is None


def test_grading_twenty_five_claims_stays_under_twenty_seconds(
    client, engine, monkeypatch
):
    def slow(server, state):
        del server, state
        time.sleep(1)
        return {**SCORED, "letter": "A"}

    monkeypatch.setattr("backend.runs.grade", slow)
    run_id = _run_with(engine, ["ok"] * 25)
    started = time.perf_counter()
    response = client.post(f"/api/runs/{run_id}/finish", json={"status": "finished"})
    assert response.status_code == 200
    assert time.perf_counter() - started < 20


def test_the_judge_call_waits_ten_seconds_without_retries(monkeypatch):
    seen: dict = {}

    class Fake:
        def __init__(self, **kwargs):
            seen["init"] = kwargs

        @property
        def alpha(self):
            return self

        @property
        def decisions(self):
            return self

        def create(self, **kwargs):
            seen["create"] = kwargs

    monkeypatch.setattr(judge, "OpenRouter", Fake)
    judge.call_judge("http://127.0.0.1:8005", {"handler": {}, "agent": {}})
    assert "server_url" not in seen["init"]
    assert seen["create"]["server_url"] == "http://127.0.0.1:8005"
    assert seen["create"]["timeout_ms"] == 10000
    assert seen["create"]["retries"].strategy == "none"


def test_the_seed_keeps_the_reason_off_the_claim(engine, client):
    with engine.connect() as conn:
        rows = conn.execute(select(handler_decisions)).all()
    assert rows
    assert all(row.reason and row.reference for row in rows)
    claim = client.get("/api/claims/CLM-1001").json()
    assert "reason" not in _keys(claim)
    assert "reference" not in _keys(claim)
