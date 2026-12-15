import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.tools import ToolException

from agent import dispatcher, graph, improver_api, main, screen, service, tools
from agent.__main__ import cli as agent_entry
from agent.screen import checker


def test_module_entrypoint():
    assert agent_entry is main.cli


def test_cli_works_one_claim(monkeypatch, capsys):
    seen: dict[str, object] = {}
    monkeypatch.setattr(
        graph, "work", lambda claim_id: seen.update(claim=claim_id) or ("done", "")
    )
    monkeypatch.setattr(sys, "argv", ["agent", "CLM-1009"])
    main.cli()
    assert seen["claim"] == "CLM-1009"
    monkeypatch.setattr(sys, "argv", ["agent"])
    main.cli()
    assert "Usage: uv run -m agent CLM-1001" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["agent", "5"])
    main.cli()
    assert "Usage: uv run -m agent CLM-1001" in capsys.readouterr().out


def test_the_agent_cant_read_the_scoreboard():
    text = Path(tools.__file__).read_text(encoding="utf-8")
    for word in ("evaluations", "scores", "handler_decisions", "rounds"):
        assert word not in text


def test_the_check_uses_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    luna = checker()
    assert luna.model_name == "openai/gpt-6-luna"
    assert luna.reasoning_effort == "none"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    free = checker()
    assert free.model_name == "openrouter/free"
    assert not free.reasoning_effort
    reads = [
        path.name
        for path in Path("agent").glob("*.py")
        if 'getenv("MODEL_NAME")' in path.read_text(encoding="utf-8")
    ]
    assert reads == ["tools.py"]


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
    for module in (tools, graph, dispatcher, main, screen):
        source = Path(str(module.__file__)).read_text()
        assert "evals" not in source
        assert "data/security" not in source
        assert "security/" not in source


def _payout(
    benefit: str, lines: list, policy_id: str, claim_id: str = "CLM-1002"
) -> tuple[str, bool]:
    try:
        content = tools.calculate_payout.invoke(
            {
                "benefit": benefit,
                "lines": lines,
                "paid_by_others": 0,
                "claim_id": claim_id,
                "policy_id": policy_id,
            }
        )
    except ToolException as exc:
        return str(exc), True
    return str(content), False


def test_calculate_payout_records_the_payout(backend):
    line = {"quantity": 1, "kind": "item", "nights": 0, "hours": 0}
    text, refused = _payout(
        "baggage",
        [
            {**line, "description": "Wool suit", "amount": 420},
            {**line, "description": "Four shirts", "amount": 120, "quantity": 4},
        ],
        "POL-2002",
    )
    assert not refused
    assert '"payout": 370.0' in text
    messages = [
        row["message"] for row in backend.get("/api/claims/CLM-1002/activity").json()
    ]
    assert "Worked out the payout: $370.00" in messages


def test_calculate_payout_returns_an_error(backend):
    text, refused = _payout("baggage", [], "POL-9999")
    assert refused
    assert "not found" in text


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
    tagged = tools.tracing("CLM-1001", "thread-1", "run-1")
    assert tagged.get("metadata") == {
        "langfuse_session_id": "CLM-1001-thread-1",
        "langfuse_tags": ["run-1"],
    }


def test_the_clients_read_the_key_when_they_are_made(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_API_KEY", "a" * 32)
    with tools.backend() as first, improver_api.backend() as improver:
        assert first.headers["X-API-Key"] == "a" * 32
        assert improver.headers["X-API-Key"] == "a" * 32
    monkeypatch.setenv("UNDERCOVER_API_KEY", "b" * 43)
    with tools.backend() as second:
        assert second.headers["X-API-Key"] == "b" * 43


def test_the_service_refuses_to_start_without_the_key(monkeypatch, capsys):
    monkeypatch.delenv("UNDERCOVER_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="UNDERCOVER_API_KEY is missing."):
        TestClient(service.app).__enter__()
    assert "UNDERCOVER_API_KEY is missing." in capsys.readouterr().err


def _claim(claim_id: str) -> dict[str, str]:
    return {"claim_id": claim_id, "thread_id": "t"}


def test_service_resumes_and_runs(monkeypatch):
    worked: list[str] = []
    monkeypatch.setattr(service, "_load_claim", _claim)
    monkeypatch.setattr(graph, "is_paused", lambda claim: True)
    monkeypatch.setattr(
        graph,
        "resume",
        lambda claim, llm=None, screen=None: worked.append(claim["claim_id"]) or True,
    )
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
        time.sleep(0.01)
    assert sorted(worked) == ["CLM-1002", "CLM-1003"]


def test_a_resume_reports_while_it_works(monkeypatch):
    reported: list[str] = []

    def report(claim_id: str) -> None:
        reported.append(claim_id)

    monkeypatch.setattr(service, "_report", report)
    service._while_working("CLM-1002", lambda: time.sleep(0.05), 0.01)
    assert "CLM-1002" in reported


def test_resume_refuses_a_sent_back_claim_someone_else_took(monkeypatch):
    def sent_back(claim_id: str) -> dict[str, str]:
        return {"claim_id": claim_id, "status": "sent_back", "thread_id": "t"}

    monkeypatch.setattr(service, "_load_claim", sent_back)
    monkeypatch.setattr(graph, "is_paused", lambda claim: True)
    monkeypatch.setattr(
        service,
        "_take",
        lambda claim_id: "This claim is not waiting to be taken.",
    )
    client = TestClient(service.app)
    refused = client.post("/claims/CLM-1002/resume")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "This claim is not waiting to be taken."


def test_resume_refuses_a_claim_that_is_not_paused(monkeypatch):
    monkeypatch.setattr(service, "_load_claim", lambda claim_id: {"claim_id": claim_id})
    monkeypatch.setattr(graph, "is_paused", lambda claim: False)
    client = TestClient(service.app)
    refused = client.post("/claims/CLM-1001/resume")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "This claim is not paused."


def test_resume_runs_beside_a_dispatch_and_off_the_request(monkeypatch):
    monkeypatch.setattr(service, "_load_claim", _claim)
    monkeypatch.setattr(graph, "is_paused", lambda claim: True)
    gate = threading.Event()
    monkeypatch.setattr(
        graph,
        "resume",
        lambda claim, llm=None, screen=None: gate.wait(2) or True,
    )
    assert service._claim_turn("dispatch")
    client = TestClient(service.app)
    started = time.perf_counter()
    accepted = client.post("/claims/CLM-1002/resume")
    elapsed = time.perf_counter() - started
    gate.set()
    service._release_turn()
    assert accepted.status_code == 202
    assert elapsed < 0.5
    paths = client.get("/openapi.json").json()["paths"]
    ids = {op["operationId"] for path in paths.values() for op in path.values()}
    assert ids == {
        "health",
        "run_claim",
        "resume_claim",
        "start_dispatch",
        "start_evaluation",
        "start_round",
        "approve_proposal",
        "reject_proposal",
        "stop_round",
    }
