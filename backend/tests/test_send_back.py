"""Send a decision back, or take it for the next dispatch."""

import logging
import threading
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select, update

from backend.actions import StoreError, now, send_back, sign_off
from backend.db import claims
from backend.tests.approvals import approve
from backend.tests.test_decisions import APPROVE_1001, APPROVE_1002
from backend.tests.test_runs import DISPATCH

NOTE = "Check the receipt against the wording."
MARCUS = "marcus.oyelaran@undercover.example"


def test_a_blank_or_long_note_is_refused(client):
    approve(client, "CLM-1002", APPROVE_1002)
    blank = client.post("/api/claims/CLM-1002/send-back", json={"note": "   "})
    assert blank.status_code == 422
    assert blank.json()["detail"] == "The note is required."
    long = client.post("/api/claims/CLM-1002/send-back", json={"note": "x" * 1001})
    assert long.status_code == 422
    assert long.json()["detail"] == "The note is at most 1,000 characters."
    kept = client.get("/api/claims/CLM-1002").json()
    assert kept["status"] == "waiting_for_sign_off"
    assert kept["decision"]["payout"] == 1150


def test_send_back_refuses_what_sign_off_refuses(anon, client, token_for, engine):
    approve(client, "CLM-1001", APPROVE_1001)
    signed = client.post("/api/claims/CLM-1001/sign-off")
    sent = client.post("/api/claims/CLM-1001/send-back", json={"note": NOTE})
    assert signed.status_code == sent.status_code == 409
    assert signed.json()["detail"] == sent.json()["detail"]

    approve(client, "CLM-1002", APPROVE_1002)
    with engine.begin() as conn:
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1002")
            .values(source_claim_id="CLM-1001")
        )
    copy_sign = client.post("/api/claims/CLM-1002/sign-off")
    copy_back = client.post("/api/claims/CLM-1002/send-back", json={"note": NOTE})
    assert copy_sign.status_code == copy_back.status_code == 409
    assert copy_sign.json()["detail"] == "An evaluation copy can't be signed off."
    assert copy_back.json()["detail"] == copy_sign.json()["detail"]

    marcus = anon.post(
        "/api/claims/CLM-1002/send-back",
        json={"note": NOTE},
        headers={"Authorization": f"Bearer {token_for(MARCUS)}"},
    )
    assert marcus.status_code == 403
    assert "can't sign off a payout over the limit" in marcus.json()["detail"]


def test_send_back_keeps_the_decision_and_asks_the_agent_to_resume(monkeypatch, client):
    calls: list[str] = []

    def record(url, **kwargs):
        calls.append(url)
        return httpx.Response(200, json={"accepted": True})

    monkeypatch.setattr("backend.agent_service.httpx.post", record)
    approve(client, "CLM-1002", APPROVE_1002)
    sent = client.post("/api/claims/CLM-1002/send-back", json={"note": NOTE})
    assert calls == ["http://127.0.0.1:9/invocations"]
    claim = sent.json()
    assert claim["status"] == "sent_back"
    assert claim["decision"] is None
    assert claim["payment"] is None
    returned = claim["returned"]
    assert len(returned) == 1
    assert returned[0]["payout"] == 1150
    assert returned[0]["note"] == NOTE
    assert returned[0]["handler_name"] == "Dana Whitfield"
    assert returned[0]["returned_at"]
    messages = client.get("/api/claims/CLM-1002/activity").json()
    assert any(NOTE in row["message"] for row in messages)


def test_send_back_stands_when_the_agent_cannot_be_reached(monkeypatch, client, caplog):
    def down(url, **kwargs):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr("backend.agent_service.httpx.post", down)
    approve(client, "CLM-1002", APPROVE_1002)
    with caplog.at_level(logging.WARNING):
        sent = client.post("/api/claims/CLM-1002/send-back", json={"note": NOTE})
    assert sent.status_code == 200
    assert sent.json()["status"] == "sent_back"
    assert sent.json()["decision"] is None
    assert "could not be reached" in caplog.text.lower()


def test_sign_off_and_send_back_cannot_both_succeed(engine, client):
    approve(client, "CLM-1002", APPROVE_1002)
    barrier = threading.Barrier(2)
    outcomes: list[tuple[int, str]] = []

    def run(fn):
        barrier.wait(timeout=5)
        try:
            claim = fn()
            outcomes.append((200, claim["status"]))
        except StoreError as exc:
            outcomes.append((exc.status_code, exc.detail))

    threads = [
        threading.Thread(
            target=run, args=(lambda: sign_off(engine, "CLM-1002", "HND-01"),)
        ),
        threading.Thread(
            target=run,
            args=(lambda: send_back(engine, "CLM-1002", "HND-01", NOTE),),
        ),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(code for code, _detail in outcomes) == [200, 409]
    claim = client.get("/api/claims/CLM-1002").json()
    if claim["status"] == "decided":
        assert claim["payment"]["amount"] == 1150
        assert claim["returned"] == []
    else:
        assert claim["status"] == "sent_back"
        assert claim["payment"] is None
        assert claim["decision"] is None
        assert len(claim["returned"]) == 1


def test_only_the_first_take_gets_the_claim(client):
    approve(client, "CLM-1002", APPROVE_1002)
    sent = client.post("/api/claims/CLM-1002/send-back", json={"note": NOTE})
    assert sent.status_code == 200
    first = client.post("/api/claims/CLM-1002/take")
    second = client.post("/api/claims/CLM-1002/take")
    assert first.status_code == 200
    assert first.json()["status"] == "in_progress"
    assert second.status_code == 409
    assert second.json()["detail"] == "This claim is not waiting to be taken."


def test_a_fresh_report_leaves_the_claim_out_of_the_dispatch(client, engine):
    heard = now()
    with engine.begin() as conn:
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1005")
            .values(status="in_progress", heard_at=heard)
        )
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1006")
            .values(status="sent_back")
        )
    run_id = client.post("/api/runs", json=DISPATCH).json()["run_id"]
    ids = [row["claim_id"] for row in client.get(f"/api/runs/{run_id}/claims").json()]
    assert "CLM-1005" not in ids
    assert "CLM-1006" in ids
    stale = (datetime.now(UTC) - timedelta(minutes=6)).isoformat(timespec="seconds")
    with engine.begin() as conn:
        conn.execute(
            update(claims).where(claims.c.claim_id == "CLM-1005").values(heard_at=stale)
        )
    later = [row["claim_id"] for row in client.get(f"/api/runs/{run_id}/claims").json()]
    assert "CLM-1005" in later
    reported = client.post(
        "/api/progress", json={"kind": "claim", "subject_id": "CLM-1005"}
    )
    assert reported.status_code == 200
    with engine.connect() as conn:
        fresh = conn.execute(
            select(claims.c.heard_at).where(claims.c.claim_id == "CLM-1005")
        ).scalar_one()
    assert fresh != stale
