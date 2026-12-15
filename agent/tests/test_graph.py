import time
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from agent import graph
from agent.tests.approvals import approve
from agent.tests.conftest import calculation, call, decision, stub
from backend.tests.test_decisions import APPROVE_1001
from backend.usage import time_segments, usage_rows, usage_total


def _messages(client, claim_id: str) -> list[str]:
    return [
        row["message"] for row in client.get(f"/api/claims/{claim_id}/activity").json()
    ]


def _approve(payout: float):
    return [
        call("get_claim"),
        call("read_section", document="policy_wording", number=3),
        calculation(payout),
        AIMessage(content=f"Approve, {payout}."),
        decision("approve", payout),
    ]


def test_a_claim_run_reads_configuration_1(backend, saver, monkeypatch):
    seen: dict[str, str] = {}
    original = graph.build_graph

    def wrap(llm, prompt, memory, screen=None, bound_tools=None):
        seen["prompt"] = prompt
        return original(llm, prompt, memory, screen, bound_tools)

    monkeypatch.setattr(graph, "build_graph", wrap)
    graph.claim_graph(stub())
    instructions = backend.get("/api/configurations/1").json()["instructions"]
    wording = backend.get("/api/documents/wording").json()["body"]
    manual = backend.get("/api/documents/manual").json()["body"]
    assert seen["prompt"] == f"{instructions.rstrip()}\n\n{wording}\n\n{manual}"
    assert "/api/configurations/" in Path(graph.__file__).read_text(encoding="utf-8")


def test_under_limit_decides_and_pays(backend, saver):
    line, todo = graph.work("CLM-1001", stub(*_approve(420)))
    claim = backend.get("/api/claims/CLM-1001").json()
    assert (line, todo) == ("CLM-1001 approve $420.00", "done")
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 420
    messages = _messages(backend, "CLM-1001")
    rows = backend.get("/api/claims/CLM-1001/activity").json()
    lookup = next(row for row in rows if row["kind"] == "lookup")
    assert lookup["detail"]["file"] == "policy_wording.md"
    assert lookup["detail"]["owner"] == "Legal"
    assert lookup["detail"]["system"]
    assert lookup["detail"]["reviewed"]
    assert messages.count("Paid $420.00.") == 1


def test_over_limit_pauses_then_sign_off_pays_once(backend, saver, monkeypatch):
    model = stub(
        calculation(1150),
        AIMessage(content="Approve 1150."),
        decision("approve", 1150),
    )
    line, _ = graph.work("CLM-1002", model)
    assert line.endswith("waiting for a handler's sign-off")
    claim = backend.get("/api/claims/CLM-1002").json()
    assert claim["status"] == "waiting_for_sign_off"
    assert claim["payment"] is None
    state = graph.claim_graph(stub()).get_state(
        {"configurable": {"thread_id": claim["thread_id"]}}
    )
    assert state.next == ("sign_off",)
    assert state.interrupts
    assert graph.is_paused(claim)
    assert graph.is_paused({"claim_id": "CLM-1002"}) is False
    assert "1000" not in Path(graph.__file__).read_text()

    signed = backend.post(
        "/api/claims/CLM-1002/sign-off", json={"handler_id": "HND-01"}
    )
    assert signed.json()["status"] == "decided"
    assert signed.json()["payment"]["amount"] == 1150
    calls = {"n": 0}
    original = graph.pay

    def counting(state):
        calls["n"] += 1
        return original(state)

    monkeypatch.setattr(graph, "pay", counting)
    assert graph.resume(signed.json(), stub()) is True
    assert calls["n"] == 0
    claim = backend.get("/api/claims/CLM-1002").json()
    assert claim["status"] == "decided"
    assert claim["thread_id"] == signed.json()["thread_id"]
    assert claim["payment"]["signed_off_by"] == "HND-01"
    assert (
        claim["payment"]["signed_off_at"] == signed.json()["sign_off"]["signed_off_at"]
    )
    assert _messages(backend, "CLM-1002").count("Paid $1,150.00.") == 1


def _state(claim):
    compiled = graph.claim_graph(stub())
    return compiled.get_state({"configurable": {"thread_id": claim["thread_id"]}})


def test_a_note_sends_the_claim_back_and_a_dispatch_resumes_it(backend, saver):
    graph.work("CLM-1002", stub(*_approve(1150)))
    first = backend.post(
        "/api/claims/CLM-1002/send-back", json={"note": "Look at the receipt."}
    )
    assert first.status_code == 200
    assert first.json()["status"] == "sent_back"
    held = graph.resume(first.json(), stub(*_approve(1150)))
    assert held is True
    waiting = backend.get("/api/claims/CLM-1002").json()
    assert waiting["status"] == "waiting_for_sign_off"
    assert _state(waiting).interrupts
    second = backend.post(
        "/api/claims/CLM-1002/send-back", json={"note": "The receipt is still short."}
    )
    assert len(second.json()["returned"]) == 2
    before = _state(second.json()).values["model_calls"]
    attempts = second.json()["attempts"]
    line, _todo = graph.work("CLM-1002", stub(*_approve(420)))
    claim = backend.get("/api/claims/CLM-1002").json()
    assert line == "CLM-1002 approve $420.00"
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 420
    assert claim["attempts"] == attempts
    assert _state(claim).values["model_calls"] == before
    texts = [
        message.content
        for message in _state(claim).values["messages"]
        if isinstance(message.content, str)
    ]
    joined = "\n".join(texts)
    assert "Dana Whitfield" in joined
    assert "senior handler's review" in joined
    assert "Look at the receipt." in joined
    assert "The receipt is still short." in joined
    instructions = Path("backend/instructions_claim.md").read_text(encoding="utf-8")
    assert "sends the decision back with a note" in instructions
    assert "senior handler's review" not in instructions


def test_stopped_claim_carries_on_from_its_last_step(backend, saver):
    replies = _approve(420)
    with pytest.raises(KeyboardInterrupt):
        graph.work("CLM-1001", stub(*replies[:2], KeyboardInterrupt()))
    stopped = backend.get("/api/claims/CLM-1001").json()
    assert stopped["status"] == "in_progress"
    assert stopped["attempts"] == 1

    lines = graph.carry_on(stub(*replies[2:]))
    claim = backend.get("/api/claims/CLM-1001").json()
    assert lines == ["CLM-1001 approve $420.00"]
    assert claim["thread_id"] == stopped["thread_id"]
    assert claim["attempts"] == 1
    assert claim["failures"] == 0
    messages = _messages(backend, "CLM-1001")
    assert messages.count("Read the claim, the policy, and the claim history") == 1
    assert "Carried on from the last saved step." in messages
    assert messages.count("Approved $420.00.") == 1


def test_error_starts_afresh(backend, saver):
    errors = [RuntimeError("provider down")] * 3
    line, todo = graph.work("CLM-1004", stub(*errors))
    first = backend.get("/api/claims/CLM-1004").json()
    assert (line, todo) == ("CLM-1004 failed and is back in the queue.", "todo")
    assert first["status"] == "waiting"
    assert first["failures"] == 1
    line, todo = graph.work("CLM-1004", stub(*errors))
    second = backend.get("/api/claims/CLM-1004").json()
    assert todo == "left_for_handler"
    assert second["attempts"] == 2
    assert second["thread_id"] != first["thread_id"]
    assert second["status"] == "left_for_handler"


def test_refusal_goes_back_to_the_model(backend, saver):
    model = stub(
        AIMessage(content="Decline."),
        decision("decline", 50),
        AIMessage(content="Decline with no payout."),
        decision("decline", 0),
    )
    line, _ = graph.work("CLM-1003", model)
    assert line == "CLM-1003 decline $0.00"
    assert backend.get("/api/claims/CLM-1003").json()["status"] == "decided"


def test_stops_at_30_model_calls(backend, saver):
    model = stub(*[call("get_claim") for _ in range(31)])
    _, todo = graph.work("CLM-1005", model)
    assert model.calls == graph.MAX_MODEL_CALLS == 30
    assert todo == "todo"


def test_decided_claim_is_not_worked_again(backend, saver):
    approve(backend, "CLM-1001", APPROVE_1001)
    backend.post("/api/claims/CLM-1001/payment", json={"amount": 420})
    model = stub()
    assert graph.work("CLM-1001", model)[1] == "done"
    assert model.calls == 0


def _priced(message, cost):
    message.response_metadata = {
        "token_usage": {"prompt_tokens": 10, "completion_tokens": 4, "cost": cost}
    }
    return message


def test_model_replies_record_usage_on_their_run(backend, saver, engine):
    text = _priced(AIMessage(content="Approve, 420."), 0.02)
    choice = _priced(decision("approve", 420), 0.03)
    graph.work("CLM-1001", stub(*_approve(420)[:3], text, choice))
    assert usage_rows(engine, "CLM-1001") == [
        {"run_id": None, "prompt_tokens": 10, "completion_tokens": 4, "cost": 0.02},
        {"run_id": None, "prompt_tokens": 10, "completion_tokens": 4, "cost": 0.03},
    ]
    other = _priced(AIMessage(content="Approve, 186."), 0.05)
    graph.work(
        "CLM-1004",
        stub(
            call("get_claim"),
            calculation(186),
            other,
            decision("approve", 186),
        ),
        run_id="run-1",
    )
    assert usage_total(engine, "run-1") == 0.05
    assert usage_total(engine, "") == 0.05


def test_a_reply_without_usage_still_decides(backend, saver, engine):
    graph.work("CLM-1001", stub(*_approve(420)))
    assert usage_rows(engine, "CLM-1001") == []
    assert backend.get("/api/claims/CLM-1001").json()["status"] == "decided"


def test_working_time_leaves_out_the_sign_off_wait(backend, saver, engine):
    graph.work("CLM-1001", stub(*_approve(420)))
    finished = time_segments(engine, "CLM-1001")
    assert len(finished) == 1
    assert finished[0] > 0

    graph.work(
        "CLM-1002",
        stub(
            calculation(1150),
            AIMessage(content="Approve 1150."),
            decision("approve", 1150),
        ),
    )
    paused = time_segments(engine, "CLM-1002")
    assert len(paused) == 1
    time.sleep(0.3)
    signed = backend.post(
        "/api/claims/CLM-1002/sign-off", json={"handler_id": "HND-01"}
    )
    graph.resume(signed.json(), stub())
    resumed = time_segments(engine, "CLM-1002")
    assert len(resumed) == 2
    assert resumed[0] == paused[0]
    assert resumed[1] < 0.2


def test_postgres_checkpointer_uses_the_schema(monkeypatch):
    seen: dict = {}

    class FakePool:
        def __init__(self, url, **kwargs):
            seen.update(kwargs)

        def connection(self):
            pool = self

            class Conn:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def execute(self, sql):
                    seen["sql"] = sql

            del pool
            return Conn()

    class FakeSaver:
        def __init__(self, pool):
            self.pool = pool

        def setup(self):
            seen["setup"] = True

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h/db")
    monkeypatch.setattr(graph, "ConnectionPool", FakePool)
    monkeypatch.setattr(graph, "PostgresSaver", FakeSaver)
    graph._pool.cache_clear()
    first = graph.checkpointer()
    second = graph.checkpointer()
    graph._pool.cache_clear()
    assert first is not second
    assert first.pool is second.pool  # pyright: ignore[reportAttributeAccessIssue]
    assert seen["max_size"] == 4
    assert seen["timeout"] == 30
    assert seen["kwargs"]["options"] == "-c search_path=undercover"
    assert seen["kwargs"]["prepare_threshold"] is None
    assert seen["sql"] == "CREATE SCHEMA IF NOT EXISTS undercover"
    assert seen["setup"]
