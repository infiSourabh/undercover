import json
import re
from pathlib import Path

from sqlalchemy import select, update

from backend.db import claims, handler_decisions, run_claims, runs
from backend.tests.approvals import MAKER, approve
from backend.tests.test_decisions import APPROVE_1001
from backend.tests.test_runs import DISPATCH

EVALUATION = {
    "kind": "evaluation",
    "n": 5,
    "set_name": "queue",
    "scope": "tiny",
    "model": "openai/gpt-6-luna",
    "reasoning": "low",
}
TINY = {"CLM-1007", "CLM-1015", "CLM-1017", "CLM-1020", "CLM-1021"}
FIXTURE = [
    ("approve", 100, "approve", 100.50),
    ("approve", 200, "decline", 0),
    ("decline", 0, "approve", 80),
    ("refer", 0, "refer", 0),
    ("approve", 50, None, None),
]


def test_tiny_queue_evaluation_copies_five_claims(client, engine):
    approve(client, "CLM-1001", APPROVE_1001)
    before = client.get("/api/claims").json()
    created = client.post("/api/runs", json=EVALUATION)
    assert created.status_code == 200
    run = created.json()
    assert client.get("/api/claims").json() == before
    assert len(run["claim_ids"]) == 5
    sources = set()
    answers = json.loads(Path("data/evals/decisions.json").read_text(encoding="utf-8"))
    for claim_id in run["claim_ids"]:
        assert re.fullmatch(r"EV-[0-9a-f]{8}", claim_id)
        claim = client.get(f"/api/claims/{claim_id}").json()
        sources.add(claim["source_claim_id"])
        assert claim["status"] == "waiting"
        assert claim["decision"] is None
        assert claim["story"]
        key = next(
            row for row in answers if row["claim_id"] == claim["source_claim_id"]
        )
        dumped = json.dumps(claim)
        assert key["reason"] not in dumped
        assert "handler_outcome" not in dumped
        assert "handler_payout" not in dumped
        with engine.connect() as conn:
            queued = conn.execute(
                select(claims.c.in_queue).where(claims.c.claim_id == claim_id)
            ).scalar_one()
        assert not queued
        refused = client.post(
            f"/api/claims/{claim_id}/sign-off", json={"handler_id": "HND-01"}
        )
        assert refused.status_code == 409
    assert sources == TINY

    dispatch = client.post("/api/runs", json=DISPATCH).json()
    taken = [
        row["claim_id"]
        for row in client.get(f"/api/runs/{dispatch['run_id']}/claims").json()
    ]
    assert all(not claim_id.startswith("EV-") for claim_id in taken)
    assert "CLM-1101" not in taken
    assert client.get("/api/claims").json() == before


def test_get_evaluation_matches_the_hand_worked_fixture(client, engine):
    run_id = "eval-fixture"
    copy_ids = []
    with engine.begin() as conn:
        source = conn.execute(
            select(claims).where(claims.c.claim_id == "CLM-1001")
        ).one()
        conn.execute(
            insert_run(run_id),
        )
        for index, (handler, handler_payout, _agent, _payout) in enumerate(FIXTURE):
            source_id = f"SRC-{index}"
            copy_id = f"EV-fixture{index}"
            copy_ids.append(copy_id)
            conn.execute(
                insert_copy(source, copy_id, source_id),
            )
            conn.execute(
                handler_decisions.insert().values(
                    set_name="queue",
                    claim_id=source_id,
                    outcome=handler,
                    payout=handler_payout,
                    tiny=True,
                    reason="A fixture reason.",
                    reference="Policy wording, section 3",
                )
            )
            conn.execute(
                runs_claim(run_id, index, copy_id),
            )
    for copy_id, (_handler, _handler_payout, agent, payout) in zip(
        copy_ids, FIXTURE, strict=True
    ):
        client.post(
            f"/api/claims/{copy_id}/usage",
            json={
                "run_id": run_id,
                "prompt_tokens": 1,
                "completion_tokens": 1,
                "cost": 0.10 * (copy_ids.index(copy_id) + 1),
            },
        )
        client.post(
            f"/api/claims/{copy_id}/time",
            json={"run_id": run_id, "seconds": 4 + 2 * copy_ids.index(copy_id)},
        )
        if agent is None:
            continue
        body = {
            "outcome": agent,
            "payout": payout,
            "explanation": "Fixture.",
            "policy_section": "3. Trip Delay",
            "decided_by": MAKER,
        }
        if agent == "approve":
            approve(client, copy_id, body)
        else:
            client.post(f"/api/claims/{copy_id}/decision", json=body)
    scored = client.get(f"/api/evaluations/{run_id}").json()
    assert scored["decision_accuracy"] == 0.4
    assert scored["accuracy"] == 0.4
    assert scored["cost_of_mistakes"] == 1630.50
    assert scored["straight_through"] == 0.6
    assert scored["model_cost_per_claim"] == 0.30
    assert scored["seconds_per_claim"] == 8
    assert scored["wall_clock_seconds"] == 12
    with engine.begin() as conn:
        conn.execute(
            update(runs).where(runs.c.run_id == run_id).values(status="stopped")
        )
    stopped = client.get(f"/api/evaluations/{run_id}").json()
    assert stopped["status"] == "stopped"
    assert stopped["decision_accuracy"] == 0.4
    assert stopped["cost_of_mistakes"] == 1630.50


def insert_run(run_id: str):
    return runs.insert().values(
        run_id=run_id,
        kind="evaluation",
        n=5,
        set_name="queue",
        scope="tiny",
        model="openai/gpt-6-luna",
        reasoning="low",
        configuration_version=1,
        status="finished",
        started_at="2026-12-05T12:00:00+00:00",
        finished_at="2026-12-05T12:00:12+00:00",
    )


def insert_copy(source, copy_id: str, source_id: str):
    values = {column.name: source._mapping[column.name] for column in claims.columns}
    values.update(
        claim_id=copy_id,
        source_claim_id=source_id,
        in_queue=False,
        status="waiting",
        thread_id=None,
        attempts=0,
    )
    return claims.insert().values(**values)


def runs_claim(run_id: str, position: int, claim_id: str):
    return run_claims.insert().values(
        run_id=run_id, position=position, claim_id=claim_id
    )
