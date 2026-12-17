"""Records and reads the Copilot uses, without a model."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select, update

from backend.db import claims, copilot_turns, runs
from backend.tests.approvals import approve
from backend.tests.test_decisions import APPROVE_1002
from backend.tests.test_evaluations import EVALUATION
from backend.tests.test_runs import DISPATCH
from conftest import DANA

MAYA = "CUS-3001"


def test_me_names_dana_and_the_copilot_model(handler, anon, client, monkeypatch):
    me = handler.get("/api/me")
    assert me.status_code == 200
    body = me.json()
    assert body["handler_id"] == "HND-01"
    assert body["name"] == "Dana Whitfield"
    assert body["email"] == DANA
    assert body["can_approve_over_limit"] is True
    assert body["model"] == "openai/gpt-6-luna"
    assert body["reasoning_effort"] == "low"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    free = handler.get("/api/me").json()
    assert free["model"] == "openrouter/free"
    assert free["reasoning_effort"] == "default"
    assert anon.get("/api/me").status_code == 401
    with_key = client.get("/api/me")
    assert with_key.status_code == 401
    assert with_key.json()["detail"] == "A valid API key is required."


def test_copilot_instructions_are_not_the_claim_agent(handler, client):
    copilot = handler.get("/api/copilot/instructions")
    assert copilot.status_code == 200
    text = copilot.json()["instructions"]
    assert "UnderCover Copilot" in text
    assert "70%" in text
    claim = client.get("/api/instructions").json()["claim"]
    assert text != claim
    assert "You are the UnderCover Agent" not in text


def test_search_and_get_customer_hide_private_fields(handler):
    found = handler.post("/api/customers/search", json={"name": "Maya"})
    assert found.status_code == 200
    assert found.json() == [{"customer_id": MAYA, "name": "Maya Patel"}]
    maya = handler.get(f"/api/customers/{MAYA}")
    assert maya.status_code == 200
    body = maya.json()
    assert body["name"] == "Maya Patel"
    assert body["customer_id"] == MAYA
    assert any(row["policy_id"] == "POL-2001" for row in body["policies"])
    assert body["previous_claims"]
    assert any(row["claim_id"] == "CLM-1001" for row in body["queue_claims"])
    dumped = json.dumps(body)
    assert "maya.patel@example.com" not in dumped
    assert "201 555" not in dumped
    assert "Wayne Street" not in dumped
    assert "1988-03-14" not in dumped
    assert "email" not in body
    assert "phone" not in body
    assert "address" not in body
    missing = handler.get("/api/customers/CUS-missing")
    assert missing.status_code == 404
    long = handler.post("/api/customers/search", json={"name": "m" * 101})
    assert long.status_code == 422


def test_over_limit_sign_offs_count_paid_payouts(handler, client):
    empty = handler.get("/api/over-limit-sign-offs")
    assert empty.status_code == 200
    assert empty.json()["paid"] == 0
    assert empty.json()["signed_off"] == 0
    assert empty.json()["approval_limit"] == 1000
    approve(client, "CLM-1002", APPROVE_1002)
    client.post("/api/claims/CLM-1002/sign-off")
    counted = handler.get("/api/over-limit-sign-offs").json()
    assert counted["paid"] == 1
    assert counted["signed_off"] == 1
    assert counted["approval_limit"] == 1000


def test_conversations_belong_to_the_handler_who_started_them(handler, marcus):
    created = handler.post("/api/conversations", json={"message": "What needs me?"})
    assert created.status_code == 200
    body = created.json()
    assert body["title"] == "What needs me?"
    assert body["messages"][0]["role"] == "handler"
    assert body["messages"][0]["body"] == "What needs me?"
    assert body["turn"]["status"] == "working"
    cid = body["conversation_id"]
    assert cid.startswith("copilot-")
    listed = handler.get("/api/conversations")
    assert listed.status_code == 200
    assert listed.json()[0]["conversation_id"] == cid
    assert listed.json()[0]["title"] == "What needs me?"
    assert marcus.get(f"/api/conversations/{cid}").status_code == 404
    busy = handler.post(
        f"/api/conversations/{cid}/messages", json={"message": "And then?"}
    )
    assert busy.status_code == 409


def test_a_failed_turn_keeps_its_message_and_a_later_one_opens(handler):
    created = handler.post("/api/conversations", json={"message": "First"}).json()
    cid = created["conversation_id"]
    failed = handler.post(
        f"/api/conversations/{cid}/turn",
        json={
            "turn_id": created["turn"]["turn_id"],
            "status": "failed",
            "answer": "I could not finish that.",
            "model_calls": 0,
            "cost": 0,
            "seconds": 1,
        },
    )
    assert failed.status_code == 200
    assert failed.json()["turn"]["status"] == "failed"
    assert failed.json()["messages"][-1]["body"] == "I could not finish that."
    assert failed.json()["messages"][-1]["role"] == "copilot"
    later = handler.post(
        f"/api/conversations/{cid}/messages", json={"message": "Try again"}
    )
    assert later.status_code == 200
    assert later.json()["turn"]["status"] == "working"
    bodies = [row["body"] for row in later.json()["messages"]]
    assert bodies == ["First", "I could not finish that.", "Try again"]


def test_overlapping_messages_leave_one_current_turn(handler):
    created = handler.post("/api/conversations", json={"message": "Hello"}).json()
    cid = created["conversation_id"]
    handler.post(
        f"/api/conversations/{cid}/turn",
        json={
            "turn_id": created["turn"]["turn_id"],
            "status": "done",
            "answer": "Hi.",
            "model_calls": 1,
            "cost": 0,
            "seconds": 1,
        },
    )
    results: list[int] = []
    barrier = threading.Barrier(2)

    def send(text: str) -> None:
        barrier.wait()
        results.append(
            handler.post(
                f"/api/conversations/{cid}/messages", json={"message": text}
            ).status_code
        )

    threads = [
        threading.Thread(target=send, args=("One",)),
        threading.Thread(target=send, args=("Two",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    current = handler.get(f"/api/conversations/{cid}").json()
    handler_turns = {
        row["turn_id"]
        for row in current["messages"]
        if row["role"] == "handler" and row["body"] in {"One", "Two"}
    }
    assert len(handler_turns) == 1
    assert current["turn"]["turn_id"] in handler_turns


def test_a_stale_working_turn_is_stopped_and_waiting_is_kept(handler, engine):
    created = handler.post("/api/conversations", json={"message": "Old"}).json()
    past = (datetime.now(UTC) - timedelta(minutes=21)).isoformat(timespec="seconds")
    with engine.begin() as conn:
        conn.execute(
            update(copilot_turns)
            .where(copilot_turns.c.turn_id == created["turn"]["turn_id"])
            .values(turn_started_at=past)
        )
    listed = handler.get("/api/conversations").json()
    assert listed[0]["status"] == "stopped"
    waiting = handler.post("/api/conversations", json={"message": "Sign off?"}).json()
    wid = waiting["conversation_id"]
    paused = handler.post(
        f"/api/conversations/{wid}/pause",
        json={
            "turn_id": waiting["turn"]["turn_id"],
            "claim_id": "CLM-1002",
            "customer_name": "Tom Becker",
            "amount": 1150,
            "reason": "Over the limit.",
        },
    )
    assert paused.status_code == 200
    assert paused.json()["turn"]["status"] == "waiting_for_confirmation"
    with engine.begin() as conn:
        conn.execute(
            update(copilot_turns)
            .where(copilot_turns.c.turn_id == waiting["turn"]["turn_id"])
            .values(turn_started_at=past)
        )
    kept = handler.get(f"/api/conversations/{wid}").json()
    assert kept["turn"]["status"] == "waiting_for_confirmation"


def test_a_stale_turn_id_does_not_change_the_new_turn(handler):
    created = handler.post("/api/conversations", json={"message": "First"}).json()
    cid = created["conversation_id"]
    old_turn = created["turn"]["turn_id"]
    started = handler.post(
        f"/api/conversations/{cid}/steps",
        json={
            "turn_id": old_turn,
            "name": "get_claim",
            "category": "claims",
            "input": "CLM-1001",
        },
    )
    assert started.status_code == 200
    handler.post(
        f"/api/conversations/{cid}/turn",
        json={
            "turn_id": old_turn,
            "status": "done",
            "answer": "Done.",
            "model_calls": 1,
            "cost": 0.01,
            "seconds": 2,
        },
    )
    later = handler.post(
        f"/api/conversations/{cid}/messages", json={"message": "Second"}
    ).json()
    new_turn = later["turn"]["turn_id"]
    assert new_turn != old_turn
    stale_step = handler.post(
        f"/api/conversations/{cid}/steps/{started.json()['step_id']}",
        json={"state": "done", "result": "late"},
    )
    assert stale_step.status_code == 409
    stale_pause = handler.post(
        f"/api/conversations/{cid}/pause",
        json={
            "turn_id": old_turn,
            "claim_id": "CLM-1002",
            "customer_name": "Tom Becker",
            "amount": 1150,
            "reason": "Late.",
        },
    )
    assert stale_pause.status_code == 409
    stale_finish = handler.post(
        f"/api/conversations/{cid}/turn",
        json={
            "turn_id": old_turn,
            "status": "failed",
            "answer": "Late fail.",
            "model_calls": 0,
            "cost": 0,
            "seconds": 0,
        },
    )
    assert stale_finish.status_code == 409
    current = handler.get(f"/api/conversations/{cid}").json()
    assert current["turn"]["turn_id"] == new_turn
    assert current["turn"]["status"] == "working"
    assert current["messages"][-1]["body"] == "Second"


def test_stubbed_starts_return_a_run_id_and_refusals_create_none(
    handler, client, engine, monkeypatch
):
    monkeypatch.setattr(
        "backend.main.ask_agent",
        lambda path, body: {"accepted": True, "run_id": "run-from-agent"},
    )
    dispatch = client.post("/api/dispatches", json={"n": 3})
    assert dispatch.status_code == 202
    assert dispatch.json()["run_id"] == "run-from-agent"
    evaluation = client.post(
        "/api/evaluations", json={"n": 5, "set_name": "held_out", "scope": "tiny"}
    )
    assert evaluation.status_code == 202
    assert evaluation.json()["run_id"] == "run-from-agent"

    def refuse(path, body):
        raise HTTPException(status_code=409, detail="A dispatch is already going.")

    monkeypatch.setattr("backend.main.ask_agent", refuse)
    refused = client.post("/api/dispatches", json={"n": 3})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "A dispatch is already going."
    with engine.connect() as conn:
        count = conn.execute(select(func.count()).select_from(runs)).scalar()
    assert count == 0


def test_get_run_for_a_dispatch_includes_queue_sent_back(handler, client, engine):
    run_id = client.post("/api/runs", json=DISPATCH).json()["run_id"]
    client.post(f"/api/runs/{run_id}/claims", json={"claim_ids": ["CLM-1001"]})
    client.post(f"/api/runs/{run_id}/finish", json={"status": "finished"})
    with engine.begin() as conn:
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1005")
            .values(status="sent_back")
        )
    found = handler.get(f"/api/runs/{run_id}")
    assert found.status_code == 200
    body = found.json()
    assert body["status"] == "finished"
    assert "CLM-1005" in body["needs_handler"]["sent_back"]
    assert "CLM-1005" not in body["claim_ids"]


def test_get_run_for_an_evaluation_has_measures_not_labels(handler, client):
    run_id = client.post("/api/runs", json=EVALUATION).json()["run_id"]
    found = handler.get(f"/api/runs/{run_id}")
    assert found.status_code == 200
    body = found.json()
    assert "accuracy" in body
    assert "straight_through" in body
    dumped = json.dumps(body)
    assert "handler_outcome" not in dumped
    assert "handler_payout" not in dumped
    assert "claims" not in body


def test_a_step_is_working_until_it_is_finished(handler):
    created = handler.post(
        "/api/conversations", json={"message": "Look up CLM-1001"}
    ).json()
    cid = created["conversation_id"]
    started = handler.post(
        f"/api/conversations/{cid}/steps",
        json={
            "turn_id": created["turn"]["turn_id"],
            "name": "get_claim",
            "category": "claims",
            "input": "CLM-1001",
        },
    )
    assert started.status_code == 200
    step_id = started.json()["step_id"]
    mid = handler.get(f"/api/conversations/{cid}").json()
    assert mid["steps"][0]["state"] == "working"
    assert mid["steps"][0]["step_id"] == step_id
    assert mid["steps"][0]["finished_at"] is None
    done = handler.post(
        f"/api/conversations/{cid}/steps/{step_id}",
        json={"state": "done", "result": "Maya Patel, trip delay"},
    )
    assert done.status_code == 200
    assert done.json()["steps"][0]["state"] == "done"
    assert done.json()["steps"][0]["result"] == "Maya Patel, trip delay"


def test_a_waiting_turn_blocks_messages_and_a_second_answer(handler):
    created = handler.post("/api/conversations", json={"message": "Sign off?"}).json()
    cid = created["conversation_id"]
    handler.post(
        f"/api/conversations/{cid}/pause",
        json={
            "turn_id": created["turn"]["turn_id"],
            "claim_id": "CLM-1002",
            "customer_name": "Tom Becker",
            "amount": 1150,
            "reason": "Over the limit.",
        },
    )
    blocked = handler.post(
        f"/api/conversations/{cid}/messages", json={"message": "Carry on"}
    )
    assert blocked.status_code == 409
    answered = handler.post(
        f"/api/conversations/{cid}/confirmation", json={"accepted": True}
    )
    assert answered.status_code == 200
    assert answered.json()["turn"]["status"] == "working"
    assert answered.json()["turn"]["confirmation_answered_at"]
    again = handler.post(
        f"/api/conversations/{cid}/confirmation", json={"accepted": False}
    )
    assert again.status_code == 409


def test_list_run_measures_omits_labeled_decisions(handler, client):
    run_id = client.post("/api/runs", json=EVALUATION).json()["run_id"]
    listed = handler.get("/api/run-measures")
    assert listed.status_code == 200
    assert listed.json()[0]["run_id"] == run_id
    dumped = json.dumps(listed.json())
    assert "handler_outcome" not in dumped
    assert "handler_payout" not in dumped


def test_copilot_routes_refuse_the_agent_key(handler, client):
    created = handler.post("/api/conversations", json={"message": "Hello"}).json()
    cid = created["conversation_id"]
    assert client.get(f"/api/conversations/{cid}").status_code == 401
    assert (
        client.post(
            f"/api/conversations/{cid}/messages", json={"message": "Next"}
        ).status_code
        == 401
    )
    paused = client.post(
        f"/api/conversations/{cid}/pause",
        json={
            "turn_id": created["turn"]["turn_id"],
            "claim_id": "CLM-1002",
            "customer_name": "Tom Becker",
            "amount": 1150,
            "reason": "Over the limit.",
        },
    )
    assert paused.status_code == 401
