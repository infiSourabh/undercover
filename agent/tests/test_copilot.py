"""The Copilot AgentCore app: ready once, then one payload at a time."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from agent import copilot, copilot_api, copilot_graph, graph

ROOT = Path(__file__).resolve().parents[2]
SIGN_IN = "handler-token"


def test_agentcore_lists_both_runtimes_and_separate_memories():
    spec = json.loads((ROOT / "agentcore" / "agentcore.json").read_text())
    names = [runtime["name"] for runtime in spec["runtimes"]]
    assert names == ["agent", "copilot"]
    by_name = {runtime["name"]: runtime for runtime in spec["runtimes"]}
    assert by_name["agent"]["entrypoint"] == "main.py"
    assert by_name["copilot"]["entrypoint"] == "copilot.py"
    assert by_name["agent"]["additionalPolicies"] == ["policy.json"]
    assert by_name["copilot"]["additionalPolicies"] == ["copilot-policy.json"]
    agent_policy = (ROOT / "runtime" / "policy.json").read_text()
    copilot_policy = (ROOT / "runtime" / "copilot-policy.json").read_text()
    assert "undercover_memory-*" in agent_policy
    assert "undercover_copilot_memory-*" in copilot_policy
    assert "undercover_memory-*" not in copilot_policy
    assert "undercover_copilot_memory-*" not in agent_policy


def _client() -> TestClient:
    copilot._ready["done"] = False
    return TestClient(copilot.app)


def test_importing_the_copilot_opens_nothing():
    script = """
import agent.graph as graph
seen = []

def opened(*args, **kwargs):
    seen.append("pool")

graph._pool = opened
graph.checkpointer = opened

import bedrock_agentcore.identity.auth as auth
created = []

class Spy:
    def __init__(self, *args, **kwargs):
        created.append("client")

    def get_api_key(self, **kwargs):
        created.append("fetch")

auth.IdentityClient = Spy

import agent.copilot as copilot
assert seen == [], seen
assert created == [], created
assert copilot._ready["done"] is False
"""
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_health_returns_healthy_and_runtime_skips_the_agent_key(monkeypatch):
    fetched: list[str] = []

    def stand_in(*, provider_name: str, into: str = "api_key"):
        def decorator(func):
            def wrapper(*args, **kwargs):
                fetched.append(provider_name)
                kwargs[into] = f"secret-{provider_name}"
                return func(*args, **kwargs)

            return wrapper

        return decorator

    monkeypatch.setattr(copilot, "requires_api_key", stand_in)
    monkeypatch.setattr(graph, "checkpointer", lambda: None)
    monkeypatch.setenv("AGENTCORE_CREDENTIAL_OPENROUTER_API_KEY_NAME", "openrouter")
    monkeypatch.setenv("AGENTCORE_CREDENTIAL_DATABASE_URL_NAME", "database")
    monkeypatch.setenv("AGENTCORE_CREDENTIAL_UNDERCOVER_API_KEY_NAME", "agent-key")
    client = _client()
    first = client.post("/invocations", json={"operation": "health"})
    assert first.json() == {"healthy": True}
    assert fetched == ["database", "openrouter"]
    assert "agent-key" not in fetched
    assert os.environ["OPENROUTER_API_KEY"] == "secret-openrouter"
    assert os.environ["DATABASE_URL"] == "secret-database"
    assert os.environ.get("UNDERCOVER_API_KEY") != "secret-agent-key"


def test_a_turn_is_accepted_at_once_and_runs_off_the_request(monkeypatch):
    monkeypatch.setattr(copilot, "_ensure_ready", lambda: None)
    gate = threading.Event()
    seen: dict[str, object] = {}

    def hold(conversation_id, turn_id, message, token, options=None):
        seen["thread"] = threading.current_thread().name
        seen["token"] = token
        assert gate.wait(2)

    dropped = {"kept": True}
    original = copilot._take_token

    def take(payload):
        token = original(payload)
        dropped["kept"] = "token" in payload
        return token

    monkeypatch.setattr(copilot_graph, "run", hold)
    monkeypatch.setattr(copilot, "_take_token", take)
    client = _client()
    payload = {
        "operation": "turn",
        "conversation_id": "copilot-abc",
        "turn_id": "turn-1",
        "message": "Look up CLM-1001",
        "token": SIGN_IN,
    }
    accepted = client.post("/invocations", json=payload)
    assert accepted.json() == {"accepted": True}
    assert dropped["kept"] is False
    assert client.get("/ping").json()["status"] == "HealthyBusy"
    gate.set()
    for _ in range(100):
        if client.get("/ping").json()["status"] == "Healthy":
            break
        time.sleep(0.01)
    assert client.get("/ping").json()["status"] == "Healthy"
    assert seen["token"] == SIGN_IN
    assert seen["thread"] != "MainThread"


def test_a_graph_exception_marks_the_turn_failed(monkeypatch):
    monkeypatch.setattr(copilot, "_ensure_ready", lambda: None)
    marked: dict[str, Any] = {}

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    def record(conversation_id, token, body):
        marked["conversation_id"] = conversation_id
        marked["token"] = token
        marked["body"] = body
        return {}

    monkeypatch.setattr(copilot_graph, "run", boom)
    monkeypatch.setattr(copilot_api, "record_turn", record)
    client = _client()
    client.post(
        "/invocations",
        json={
            "operation": "turn",
            "conversation_id": "copilot-abc",
            "turn_id": "turn-1",
            "message": "Hello",
            "token": SIGN_IN,
        },
    )
    for _ in range(100):
        if copilot.app.get_async_task_info()["active_count"] == 0:
            break
        time.sleep(0.01)
    assert copilot.app.get_async_task_info()["active_count"] == 0
    assert marked["conversation_id"] == "copilot-abc"
    assert marked["body"]["turn_id"] == "turn-1"
    assert marked["body"]["status"] == "failed"
    assert client.get("/ping").json()["status"] == "Healthy"


def test_resume_drops_the_token_from_the_payload(monkeypatch):
    monkeypatch.setattr(copilot, "_ensure_ready", lambda: None)
    seen: dict[str, object] = {}

    def capture(conversation_id, turn_id, accepted, token, options=None):
        seen.update(
            conversation_id=conversation_id,
            turn_id=turn_id,
            accepted=accepted,
            token=token,
        )

    dropped = {"kept": True}
    original = copilot._take_token

    def take(payload):
        token = original(payload)
        dropped["kept"] = "token" in payload
        return token

    monkeypatch.setattr(copilot_graph, "resume", capture)
    monkeypatch.setattr(copilot, "_take_token", take)
    client = _client()
    payload = {
        "operation": "resume",
        "conversation_id": "copilot-abc",
        "turn_id": "turn-1",
        "accepted": True,
        "token": SIGN_IN,
    }
    accepted = client.post("/invocations", json=payload)
    assert accepted.json() == {"accepted": True}
    assert dropped["kept"] is False
    for _ in range(100):
        if copilot.app.get_async_task_info()["active_count"] == 0:
            break
        time.sleep(0.01)
    assert seen["accepted"] is True
    assert seen["token"] == SIGN_IN
