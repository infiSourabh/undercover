import sys
from pathlib import Path

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from agent import graph, main, service, tools
from agent.__main__ import cli as agent_entry
from agent.tests.conftest import call, stub
from backend.runs import failure_count
from backend.tests.test_decisions import APPROVE_1001


def _decline(client, claim_id: str) -> None:
    client.post(
        f"/api/claims/{claim_id}/decision",
        json={
            "outcome": "decline",
            "payout": 0,
            "explanation": "Outside the cover.",
            "policy_section": "9. General exclusions",
        },
    )


def _queue(*steps) -> list[AIMessage]:
    return [*[call(name, **args) for name, args in steps], AIMessage("Run finished.")]


def _fake_run(client, worked: list[str], fail: frozenset[str] = frozenset()):
    def fake_run(claim_id: str, thread_id: str, llm=None, run_id: str = "") -> str:
        worked.append(claim_id)
        if claim_id in fail:
            raise RuntimeError("model failed")
        _decline(client, claim_id)
        return thread_id

    return fake_run


def test_run_queue_caps_the_run(monkeypatch, backend, saver):
    worked: list[str] = []
    monkeypatch.setattr(graph, "run", _fake_run(backend, worked))
    items = [
        {"claim_id": "CLM-1001", "status": "todo"},
        {"claim_id": "CLM-1002", "status": "todo"},
    ]
    main.run_queue(
        2,
        stub(
            *_queue(
                ("update_todos", {"items": items}),
                ("work_claim", {"claim_id": "CLM-1001"}),
                ("work_claim", {"claim_id": "CLM-1002"}),
                ("finish", {"summary": "Decided two claims."}),
            )
        ),
    )
    current = backend.get("/api/runs/current").json()
    assert [item["status"] for item in current["items"]] == ["done", "done"]
    assert current["summary"] == "Decided two claims."
    assert worked == ["CLM-1001", "CLM-1002"]
    assert backend.get("/api/claims/CLM-1003").json()["status"] == "waiting"


def test_failed_claim_does_not_stop_the_run(monkeypatch, backend, saver):
    monkeypatch.setattr(main, "catch_up", lambda: None)
    worked: list[str] = []
    monkeypatch.setattr(
        graph, "run", _fake_run(backend, worked, frozenset({"CLM-1004"}))
    )
    main.run_queue(
        2,
        stub(
            *_queue(
                ("work_claim", {"claim_id": "CLM-1004"}),
                ("work_claim", {"claim_id": "CLM-1005"}),
                ("finish", {"summary": "Kept going."}),
            )
        ),
    )
    assert worked == ["CLM-1004", "CLM-1005"]
    assert backend.get("/api/claims/CLM-1004").json()["status"] == "waiting"
    assert backend.get("/api/runs/current").json()["summary"] == "Kept going."


def test_second_failure_is_left_for_a_handler(monkeypatch, backend, saver, engine):
    monkeypatch.setattr(main, "catch_up", lambda: None)
    worked: list[str] = []
    monkeypatch.setattr(
        graph, "run", _fake_run(backend, worked, frozenset({"CLM-1004"}))
    )
    main.run_queue(
        1,
        stub(
            *_queue(
                ("work_claim", {"claim_id": "CLM-1004"}),
                ("work_claim", {"claim_id": "CLM-1004"}),
                ("work_claim", {"claim_id": "CLM-1004"}),
                ("finish", {"summary": "Left one claim."}),
            )
        ),
    )
    assert worked == ["CLM-1004", "CLM-1004"]
    claim = backend.get("/api/claims/CLM-1004").json()
    assert claim["status"] == "left_for_handler"
    assert failure_count(engine, "CLM-1004") == 2


def test_catch_up_works_one_missed_claim(monkeypatch, backend, saver):
    worked: list[str] = []
    monkeypatch.setattr(graph, "run", _fake_run(backend, worked))
    main.run_queue(
        2,
        stub(
            *_queue(
                ("work_claim", {"claim_id": "CLM-1001"}),
                ("finish", {"summary": "Checked the queue."}),
            )
        ),
    )
    assert worked == ["CLM-1001", "CLM-1002"]
    assert backend.get("/api/claims/CLM-1003").json()["status"] == "waiting"


def test_second_work_does_not_decide_again(monkeypatch, backend, saver):
    monkeypatch.setattr(main, "catch_up", lambda: None)
    worked: list[str] = []

    def fake_run(claim_id: str, thread_id: str, llm=None, run_id: str = "") -> str:
        worked.append(claim_id)
        backend.post("/api/claims/CLM-1001/decision", json=APPROVE_1001)
        backend.post("/api/claims/CLM-1001/payment", json={"amount": 420})
        return thread_id

    monkeypatch.setattr(graph, "run", fake_run)
    main.run_queue(
        1,
        stub(
            *_queue(
                ("work_claim", {"claim_id": "CLM-1001"}),
                ("work_claim", {"claim_id": "CLM-1001"}),
                ("finish", {"summary": "Paid once."}),
            )
        ),
    )
    assert worked == ["CLM-1001"]
    assert backend.get("/api/claims/CLM-1001").json()["payment"]["amount"] == 420


def test_stopped_queue_run_is_finished_by_the_next(monkeypatch, backend, saver):
    monkeypatch.setattr(main, "catch_up", lambda: None)
    stopped = backend.post("/api/runs", json={"max_claims": 3}).json()
    main.run_queue(5, stub(*_queue(("finish", {"summary": "Finished it."}))))
    current = backend.get("/api/runs/current").json()
    assert current["run_id"] == stopped["run_id"]
    assert current["max_claims"] == 3
    assert current["summary"] == "Finished it."


def test_module_entrypoint():
    assert agent_entry is main.cli


def test_cli_carries_on_then_chooses_a_run(monkeypatch, backend):
    seen: dict[str, object] = {}
    monkeypatch.setattr(
        graph, "carry_on", lambda: seen.setdefault("carried", True) and []
    )
    monkeypatch.setattr(main, "run_queue", lambda cap, llm=None: seen.update(cap=cap))
    monkeypatch.setattr(
        graph, "work", lambda claim_id: seen.update(claim=claim_id) or ("", "")
    )
    monkeypatch.setattr(sys, "argv", ["agent", "5"])
    main.cli()
    assert seen["cap"] == 5
    assert seen["carried"]
    monkeypatch.setattr(sys, "argv", ["agent", "CLM-1009"])
    main.cli()
    assert seen["claim"] == "CLM-1009"
    monkeypatch.setattr(sys, "argv", ["agent"])
    main.cli()
    assert seen["cap"] == 25


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    default = tools.model()
    assert default.model_name == "openai/gpt-6-luna"
    assert default.reasoning_effort == "low"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    override = tools.model()
    assert override.model_name == "openrouter/free"
    assert override.reasoning_effort is None


def test_tools_do_not_read_held_out_data():
    for module in (tools, graph, main):
        source = Path(str(module.__file__)).read_text()
        assert "evals" not in source
        assert "security" not in source


def test_calculate_payout_records_the_payout(backend):
    line = {"quantity": 1, "kind": "item", "nights": 0, "hours": 0}
    result = tools.calculate_payout.invoke(
        {
            "claim_id": "CLM-1002",
            "policy_id": "POL-2002",
            "benefit": "baggage",
            "lines": [
                {**line, "description": "Wool suit", "amount": 420},
                {**line, "description": "Four shirts", "amount": 120, "quantity": 4},
            ],
            "paid_by_others": 0,
        }
    )
    assert '"payout": 370.0' in result
    messages = [
        row["message"] for row in backend.get("/api/claims/CLM-1002/activity").json()
    ]
    assert "Worked out the payout: $370.00" in messages


def test_calculate_payout_returns_an_error(backend):
    detail = tools.calculate_payout.invoke(
        {
            "claim_id": "CLM-1002",
            "policy_id": "POL-9999",
            "benefit": "baggage",
            "lines": [],
            "paid_by_others": 0,
        }
    )
    assert "not found" in detail


def test_tracing_only_with_langfuse_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    config = tools.tracing("CLM-1001", "thread-1")
    assert "callbacks" not in config
    assert config.get("configurable") == {"thread_id": "thread-1"}
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setattr(tools, "CallbackHandler", lambda: "handler")
    config = tools.tracing("CLM-1001", "thread-1")
    assert config.get("callbacks") == ["handler"]
    assert config.get("metadata") == {"langfuse_session_id": "CLM-1001-thread-1"}


def test_service_resumes_and_runs(monkeypatch):
    worked: list[str] = []
    monkeypatch.setattr(
        graph, "work", lambda claim_id: worked.append(claim_id) or ("ok", "done")
    )
    client = TestClient(service.app)
    assert client.get("/health").json() == {"status": "ok"}
    assert client.post("/claims/CLM-1002/resume").status_code == 202
    assert client.post("/claims/CLM-1003/run").status_code == 202
    for _ in range(100):
        if len(worked) == 2:
            break
        __import__("time").sleep(0.01)
    assert sorted(worked) == ["CLM-1002", "CLM-1003"]
    paths = client.get("/openapi.json").json()["paths"]
    ids = {op["operationId"] for path in paths.values() for op in path.values()}
    assert ids == {"health", "run_claim", "resume_claim"}
