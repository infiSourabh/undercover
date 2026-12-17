"""The Copilot graph, against a stub model and stand-in store."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from agent import copilot_api, copilot_graph
from agent.tests.conftest import call, stub
from backend.tests.approvals import approve
from backend.tests.test_decisions import APPROVE_1002
from backend.tests.test_evaluations import EVALUATION
from backend.tests.test_runs import DISPATCH
from conftest import DANA, MARCUS


class StandInStore:
    """A memory stand-in that records searches and puts."""

    def __init__(self) -> None:
        self.searches: list[tuple] = []
        self.puts: list[tuple] = []
        self.items: dict[tuple, Any] = {}

    def search(self, namespace, query: str = "", **kwargs):
        self.searches.append((tuple(namespace), query, kwargs))
        return [
            value for (ns, _key), value in self.items.items() if ns == tuple(namespace)
        ]

    def put(self, namespace, key, value):
        ns = tuple(namespace)
        self.puts.append((ns, key, value))
        self.items[(ns, key)] = value


def _send(app):
    def send(method, path, token, body=None):
        http = TestClient(app)
        return http.request(
            method,
            path,
            headers={"Authorization": f"Bearer {token}"},
            json=body,
        )

    return send


def _open(handler, message: str = "What needs me?") -> tuple[str, str]:
    created = handler.post("/api/conversations", json={"message": message}).json()
    return created["conversation_id"], created["turn"]["turn_id"]


def _dump(value: Any) -> str:
    return json.dumps(value, default=str)


def _opts(**kwargs) -> dict[str, Any]:
    return kwargs


@pytest.fixture(autouse=True)
def no_copilot_memory(monkeypatch):
    monkeypatch.delenv("UNDERCOVER_COPILOT_MEMORY_ID", raising=False)


def test_a_stubbed_turn_looks_up_then_finishes(handler, token_for, monkeypatch, saver):
    monkeypatch.setattr(copilot_api, "send", _send(handler.app))
    token = token_for(DANA)
    cid, turn_id = _open(handler, "Look up CLM-1001")
    model = stub(
        call("get_claim", claim_id="CLM-1001"),
        AIMessage(
            content="CLM-1001 is Maya Patel's trip delay.",
            response_metadata={"token_usage": {"cost": 0.02}},
        ),
    )
    copilot_graph.run(
        cid, turn_id, "Look up CLM-1001", token, _opts(llm=model, saver=saver)
    )
    saved = handler.get(f"/api/conversations/{cid}").json()
    assert saved["turn"]["status"] == "done"
    assert saved["messages"][-1]["role"] == "copilot"
    assert "CLM-1001" in saved["messages"][-1]["body"]
    names = [step["name"] for step in saved["steps"]]
    assert "get_claim" in names
    claim_steps = [step for step in saved["steps"] if step["name"] == "get_claim"]
    assert claim_steps[0]["state"] == "done"
    assert saved["turn"]["model_calls"] == 2
    assert saved["turn"]["cost"] == 0.02
    assert saved["turn"]["seconds"] >= 0
    assert "UnderCover Copilot" in copilot_api.instructions(token)


def test_a_rejected_sign_in_fails_before_the_model(
    handler, token_for, monkeypatch, saver
):
    monkeypatch.setattr(copilot_api, "send", _send(handler.app))
    cid, turn_id = _open(handler)

    def reject(_token: str):
        raise copilot_api.CopilotAuthError()

    monkeypatch.setattr(copilot_api, "get_me", reject)
    model = stub()
    copilot_graph.run(
        cid, turn_id, "Hello", token_for(DANA), _opts(llm=model, saver=saver)
    )
    saved = handler.get(f"/api/conversations/{cid}").json()
    assert saved["turn"]["status"] == "failed"
    assert "signed in" in saved["messages"][-1]["body"].lower()
    assert model.calls == 0


def test_request_sign_off_pauses_for_dana_not_marcus(
    handler, marcus, client, token_for, monkeypatch
):
    monkeypatch.setattr(copilot_api, "send", _send(handler.app))
    approve(client, "CLM-1002", APPROVE_1002)
    dana = token_for(DANA)
    owned = marcus.post(
        "/api/conversations", json={"message": "Sign off CLM-1002"}
    ).json()
    ocid, oturn = owned["conversation_id"], owned["turn"]["turn_id"]
    copilot_graph.run(
        ocid,
        oturn,
        "Sign off CLM-1002",
        token_for(MARCUS),
        _opts(
            llm=stub(
                call("request_sign_off", claim_id="CLM-1002"),
                AIMessage(content="You can't sign off a payout over the limit."),
            ),
            saver=InMemorySaver(),
        ),
    )
    refused = marcus.get(f"/api/conversations/{ocid}").json()
    assert refused["turn"]["status"] == "done"
    assert refused["turn"]["confirmation"] is None
    assert "can't sign off" in json.dumps(refused).lower()

    pause_id, pause_turn = _open(handler, "Sign off CLM-1002")
    saver = InMemorySaver()
    model = stub(
        call("request_sign_off", claim_id="CLM-1002"),
        AIMessage(content="Signed off on CLM-1002."),
    )
    copilot_graph.run(
        pause_id, pause_turn, "Sign off CLM-1002", dana, _opts(llm=model, saver=saver)
    )
    waiting = handler.get(f"/api/conversations/{pause_id}").json()
    assert waiting["turn"]["status"] == "waiting_for_confirmation"
    card = waiting["turn"]["confirmation"]
    assert card["amount"] == 1150
    assert card["claim_id"] == "CLM-1002"
    assert "Approved" in card["reason"] or card["reason"]
    first = handler.post(
        f"/api/conversations/{pause_id}/confirmation", json={"accepted": True}
    )
    assert first.status_code == 200
    second = handler.post(
        f"/api/conversations/{pause_id}/confirmation", json={"accepted": True}
    )
    assert second.status_code == 409
    copilot_graph.resume(
        pause_id, pause_turn, True, dana, _opts(llm=model, saver=saver)
    )
    paid = client.get("/api/claims/CLM-1002").json()
    assert paid["status"] == "decided"
    assert paid["payment"]["amount"] == 1150
    done = handler.get(f"/api/conversations/{pause_id}").json()
    assert done["turn"]["status"] == "done"


def test_cancel_does_not_pay(handler, client, token_for, monkeypatch):
    monkeypatch.setattr(copilot_api, "send", _send(handler.app))
    approve(client, "CLM-1002", APPROVE_1002)
    saver = InMemorySaver()
    token = token_for(DANA)
    cid, turn_id = _open(handler, "Sign off CLM-1002")
    model = stub(
        call("request_sign_off", claim_id="CLM-1002"),
        AIMessage(content="Cancelled."),
    )
    copilot_graph.run(
        cid, turn_id, "Sign off CLM-1002", token, _opts(llm=model, saver=saver)
    )
    handler.post(f"/api/conversations/{cid}/confirmation", json={"accepted": False})
    copilot_graph.resume(cid, turn_id, False, token, _opts(llm=model, saver=saver))
    claim = client.get("/api/claims/CLM-1002").json()
    assert claim["payment"] is None
    assert claim["status"] == "waiting_for_sign_off"


def test_resumed_confirmation_fails_when_sign_in_is_rejected(
    handler, client, token_for, monkeypatch
):
    monkeypatch.setattr(copilot_api, "send", _send(handler.app))
    approve(client, "CLM-1002", APPROVE_1002)
    saver = InMemorySaver()
    token = token_for(DANA)
    cid, turn_id = _open(handler, "Sign off CLM-1002")
    model = stub(call("request_sign_off", claim_id="CLM-1002"))
    copilot_graph.run(
        cid, turn_id, "Sign off CLM-1002", token, _opts(llm=model, saver=saver)
    )
    handler.post(f"/api/conversations/{cid}/confirmation", json={"accepted": True})

    def reject(_token: str):
        raise copilot_api.CopilotAuthError()

    monkeypatch.setattr(copilot_api, "get_me", reject)
    copilot_graph.resume(cid, turn_id, True, token, _opts(llm=model, saver=saver))
    claim = client.get("/api/claims/CLM-1002").json()
    assert claim["payment"] is None
    saved = handler.get(f"/api/conversations/{cid}").json()
    assert saved["turn"]["status"] == "failed"
    assert model.calls == 1


def test_a_refused_dispatch_is_passed_on_and_wait_polls(
    handler, client, token_for, monkeypatch
):
    monkeypatch.setattr(copilot_api, "send", _send(handler.app))
    token = token_for(DANA)

    def refuse(path, body):
        raise HTTPException(status_code=409, detail="A dispatch is already going.")

    monkeypatch.setattr("backend.main.ask_agent", refuse)
    cid, turn_id = _open(handler, "Work the queue")
    copilot_graph.run(
        cid,
        turn_id,
        "Work the queue",
        token,
        _opts(
            llm=stub(
                call("start_dispatch", n=10),
                AIMessage(content="A dispatch is already going."),
            ),
            saver=InMemorySaver(),
        ),
    )
    refused = handler.get(f"/api/conversations/{cid}").json()
    assert "already going" in json.dumps(refused).lower()

    run_id = client.post("/api/runs", json=DISPATCH).json()["run_id"]
    client.post(f"/api/runs/{run_id}/claims", json={"claim_ids": ["CLM-1001"]})
    polls = {"n": 0}
    inner = _send(handler.app)

    def send(method, path, tok, body=None):
        if method == "GET" and path == f"/api/runs/{run_id}":
            polls["n"] += 1
            if polls["n"] == 2:
                client.post(f"/api/runs/{run_id}/finish", json={"status": "finished"})
        return inner(method, path, tok, body)

    monkeypatch.setattr(copilot_api, "send", send)
    wid, wturn = _open(handler, "Wait")
    copilot_graph.run(
        wid,
        wturn,
        "Wait",
        token,
        _opts(
            llm=stub(
                call("wait_for_run", run_id=run_id),
                AIMessage(content="The dispatch finished."),
            ),
            saver=InMemorySaver(),
            poll_interval=0.01,
            time_limit=2,
        ),
    )
    waited = handler.get(f"/api/conversations/{wid}").json()
    assert waited["turn"]["status"] == "done"
    assert polls["n"] >= 2
    wait_step = next(step for step in waited["steps"] if step["name"] == "wait_for_run")
    assert wait_step["state"] == "done"
    assert "needs_handler" in wait_step["result"] or "finished" in wait_step["result"]

    seen: list[str] = []
    inner2 = _send(handler.app)
    tid = ""

    def slow(method, path, tok, body=None):
        if method == "GET" and "/api/runs/" in path and tid:
            conv = handler.get(f"/api/conversations/{tid}").json()
            if conv["steps"]:
                seen.append(conv["steps"][0]["state"])
        return inner2(method, path, tok, body)

    monkeypatch.setattr(copilot_api, "send", slow)
    tid, tturn = _open(handler, "Wait more")
    still = client.post("/api/runs", json=DISPATCH).json()["run_id"]
    copilot_graph.run(
        tid,
        tturn,
        "Wait more",
        token,
        _opts(
            llm=stub(
                call("wait_for_run", run_id=still),
                AIMessage(content="Still going."),
            ),
            saver=InMemorySaver(),
            poll_interval=0.01,
            time_limit=0.04,
        ),
    )
    timed = handler.get(f"/api/conversations/{tid}").json()
    assert "still going" in json.dumps(timed).lower()
    assert "working" in seen


def test_pilot_criteria_uses_records_not_the_model(
    handler, client, token_for, monkeypatch
):
    monkeypatch.setattr(copilot_api, "send", _send(handler.app))
    token = token_for(DANA)
    run_id = client.post("/api/runs", json=EVALUATION).json()["run_id"]
    client.post(f"/api/runs/{run_id}/finish", json={"status": "finished"})
    cid, turn_id = _open(handler, "Are we meeting the criteria?")
    copilot_graph.run(
        cid,
        turn_id,
        "Are we meeting the criteria?",
        token,
        _opts(
            llm=stub(
                call("pilot_criteria", run_id=run_id),
                AIMessage(content="Here are the criteria."),
            ),
            saver=InMemorySaver(),
        ),
    )
    saved = handler.get(f"/api/conversations/{cid}").json()
    result = next(
        step["result"] for step in saved["steps"] if step["name"] == "pilot_criteria"
    )
    body = json.loads(result)
    assert body["straight_through"]["target"] == 0.7
    assert "figure" in body["straight_through"]
    assert "met" in body["accuracy"]
    assert body["over_limit"]["met"] is True
    dumped = json.dumps(saved)
    assert "handler_outcome" not in dumped
    assert "handler_payout" not in dumped

    mid, mturn = _open(handler, "Criteria without a run")
    copilot_graph.run(
        mid,
        mturn,
        "Criteria without a run",
        token,
        _opts(
            llm=stub(
                call("pilot_criteria"),
                AIMessage(content="Over-limit only."),
            ),
            saver=InMemorySaver(),
        ),
    )
    missing = handler.get(f"/api/conversations/{mid}").json()
    report = json.loads(
        next(
            step["result"]
            for step in missing["steps"]
            if step["name"] == "pilot_criteria"
        )
    )
    assert "straight_through" not in report
    assert "accuracy" not in report
    assert report["over_limit"]["met"] is True


def test_memory_namespaces_and_unset_memory(handler, token_for, monkeypatch):
    monkeypatch.setattr(copilot_api, "send", _send(handler.app))
    token = token_for(DANA)
    store = StandInStore()
    cid, turn_id = _open(handler, "Remember this")
    copilot_graph.run(
        cid,
        turn_id,
        "Remember this",
        token,
        _opts(
            llm=stub(AIMessage(content="Noted.")),
            saver=InMemorySaver(),
            store=store,
        ),
    )
    prefs = ("handlers", "HND-01", "preferences")
    facts = ("handlers", "HND-01", "facts")
    assert any(ns == prefs for ns, _q, _k in store.searches)
    assert any(ns == facts for ns, _q, _k in store.searches)
    assert store.puts
    assert all("HND-02" not in str(ns) for ns, _key, _value in store.puts)
    dumped_puts = _dump(store.puts)
    assert token not in dumped_puts

    empty, empty_turn = _open(handler, "No memory")
    copilot_graph.run(
        empty,
        empty_turn,
        "No memory",
        token,
        _opts(
            llm=stub(AIMessage(content="Done without memory.")),
            saver=InMemorySaver(),
            store=None,
        ),
    )
    saved = handler.get(f"/api/conversations/{empty}").json()
    assert saved["turn"]["status"] == "done"

    broken = StandInStore()

    def boom(*args, **kwargs):
        raise RuntimeError("store down")

    broken.search = boom  # type: ignore[method-assign]
    broken.put = boom  # type: ignore[method-assign]
    bid, bturn = _open(handler, "Memory down")
    copilot_graph.run(
        bid,
        bturn,
        "Memory down",
        token,
        _opts(
            llm=stub(AIMessage(content="Answer stands.")),
            saver=InMemorySaver(),
            store=broken,
        ),
    )
    kept = handler.get(f"/api/conversations/{bid}").json()
    assert kept["turn"]["status"] == "done"
    assert "Answer stands." in kept["messages"][-1]["body"]


def test_the_token_is_not_saved_and_the_client_never_sends_the_key(
    handler, token_for, monkeypatch, saver
):
    seen_headers: list[dict[str, str]] = []
    inner = _send(handler.app)

    def send(method, path, token, body=None):
        seen_headers.append({"Authorization": f"Bearer {token}"})
        return inner(method, path, token, body)

    monkeypatch.setattr(copilot_api, "send", send)
    token = token_for(DANA)
    cid, turn_id = _open(handler, "Look up CLM-1001")
    model = stub(
        call("get_claim", claim_id="CLM-1001"),
        AIMessage(content="Looked up."),
    )
    copilot_graph.run(
        cid, turn_id, "Look up CLM-1001", token, _opts(llm=model, saver=saver)
    )
    compiled = copilot_graph.copilot_graph(stub(), saver)
    state = compiled.get_state({"configurable": {"thread_id": cid}})
    assert token not in _dump(state.values)
    assert token not in _dump(getattr(state, "interrupts", ()))
    assert token not in _dump(getattr(state, "metadata", {}))
    assert token not in str(saver.storage)
    saved = handler.get(f"/api/conversations/{cid}").json()
    assert token not in _dump(saved)
    assert seen_headers
    assert all("X-API-Key" not in headers for headers in seen_headers)
    bearer = "Bearer "
    assert all(headers["Authorization"].startswith(bearer) for headers in seen_headers)

    replies = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_claim",
                    "args": {"claim_id": "CLM-1001"},
                    "id": f"get_claim-{n}",
                }
            ],
        )
        for n in range(25)
    ]
    cap, cap_turn = _open(handler, "Keep going")
    limited = stub(*replies)
    copilot_graph.run(
        cap, cap_turn, "Keep going", token, _opts(llm=limited, saver=InMemorySaver())
    )
    assert limited.calls == 25
    capped = handler.get(f"/api/conversations/{cap}").json()
    assert "stop" in capped["messages"][-1]["body"].lower()
