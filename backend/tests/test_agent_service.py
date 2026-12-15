"""The app's two ways of calling the agent."""

from __future__ import annotations

import json
import os
from http import HTTPStatus
from typing import Any, cast

import httpx
import pytest
from botocore.exceptions import ClientError, ConnectionError, ReadTimeoutError
from fastapi import HTTPException
from sqlalchemy import func, select

from backend import agent_service
from backend.db import runs

_RELOAD = "Reload the page to see whether it went through."
_DOWN = "The agent isn't running."


def test_the_laptop_route_sends_the_key_and_a_refusal(monkeypatch):
    seen: dict[str, object] = {}

    def post(url, json=None, headers=None, timeout=None):
        seen["url"] = url
        seen["json"] = json
        seen["headers"] = headers
        seen["timeout"] = timeout
        return httpx.Response(200, json={"refused": "A dispatch is already going."})

    monkeypatch.setattr(agent_service.httpx, "post", post)
    with pytest.raises(HTTPException) as caught:
        agent_service.ask_agent("/dispatches", {"n": 3})
    assert caught.value.status_code == HTTPStatus.CONFLICT
    assert caught.value.detail == "A dispatch is already going."
    assert seen["url"] == "http://127.0.0.1:9/invocations"
    assert seen["json"] == {"operation": "start_dispatch", "n": 3}
    assert seen["headers"] == {
        "Authorization": f"Bearer {os.environ['UNDERCOVER_API_KEY']}"
    }
    assert seen["timeout"] == 10


def test_the_laptop_route_passes_on_an_acceptance(monkeypatch):
    monkeypatch.setattr(
        agent_service.httpx,
        "post",
        lambda *args, **kwargs: httpx.Response(200, json={"accepted": True}),
    )
    assert agent_service.request_run("CLM-1001") == {"accepted": True}


def test_a_connection_that_never_opens_is_not_taken(monkeypatch):
    def post(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(agent_service.httpx, "post", post)
    with pytest.raises(HTTPException) as caught:
        agent_service.request_run("CLM-1001")
    assert caught.value.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert caught.value.detail == _DOWN


def test_an_error_answer_is_not_taken(monkeypatch):
    monkeypatch.setattr(
        agent_service.httpx,
        "post",
        lambda *args, **kwargs: httpx.Response(500, json={"error": "boom"}),
    )
    with pytest.raises(HTTPException) as caught:
        agent_service.ask_agent(
            "/evaluations", {"n": 5, "set_name": "queue", "scope": "all"}
        )
    assert caught.value.detail == _DOWN


def test_a_timeout_or_a_cut_off_answer_changes_nothing(monkeypatch, client, engine):
    def slow(*args, **kwargs):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(agent_service.httpx, "post", slow)
    timed = client.post("/api/dispatches", json={"n": 3})
    assert timed.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert timed.json()["detail"] == _RELOAD

    monkeypatch.setattr(
        agent_service.httpx,
        "post",
        lambda *args, **kwargs: httpx.Response(200, content=b"not-json"),
    )
    cut = client.post(
        "/api/evaluations", json={"n": 5, "set_name": "held_out", "scope": "tiny"}
    )
    assert cut.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert cut.json()["detail"] == _RELOAD
    with engine.connect() as conn:
        count = conn.execute(select(func.count()).select_from(runs)).scalar()
    assert count == 0


def test_notify_keeps_the_claim_when_the_agent_times_out(monkeypatch, caplog):
    def slow(*args, **kwargs):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(agent_service.httpx, "post", slow)
    with caplog.at_level("WARNING"):
        agent_service.notify_agent("CLM-1002")
    assert "could not be reached" in caplog.text.lower()


class _Body:
    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    def read(self) -> bytes:
        return self.raw


def test_the_runtime_route_uses_one_session_and_no_key(monkeypatch):
    seen: dict[str, object] = {}

    class Client:
        def invoke_agent_runtime(self, **kwargs):
            seen["kwargs"] = kwargs
            return {"response": _Body(b'{"accepted": true}'), "statusCode": 200}

    def factory(name, **kwargs):
        seen["name"] = name
        seen["region"] = kwargs.get("region_name")
        seen["config"] = kwargs["config"]
        return Client()

    monkeypatch.setenv(
        "UNDERCOVER_AGENT_RUNTIME",
        "arn:aws:bedrock-agentcore:us-east-1:1:runtime/agent",
    )
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setattr(agent_service.boto3, "client", factory)
    assert agent_service.send({"operation": "health"}) == {"accepted": True}
    sent = seen["kwargs"]
    assert isinstance(sent, dict)
    assert seen["name"] == "bedrock-agentcore"
    assert seen["region"] == "us-east-1"
    assert len(str(sent["runtimeSessionId"])) >= 33
    assert "Authorization" not in sent
    assert json.loads(sent["payload"]) == {"operation": "health"}
    config = cast(Any, seen["config"])
    assert config.retries["total_max_attempts"] == 1
    assert config.connect_timeout == 5
    assert config.read_timeout == 20


def test_a_runtime_connection_error_is_not_taken_and_a_read_timeout_waits(monkeypatch):
    monkeypatch.setenv(
        "UNDERCOVER_AGENT_RUNTIME",
        "arn:aws:bedrock-agentcore:us-east-1:1:runtime/agent",
    )
    monkeypatch.setenv("AWS_REGION", "us-east-1")

    class Down:
        def invoke_agent_runtime(self, **kwargs):
            raise ConnectionError(error="refused")

    monkeypatch.setattr(agent_service.boto3, "client", lambda *args, **kwargs: Down())
    with pytest.raises(HTTPException) as missed:
        agent_service.send({"operation": "health"})
    assert missed.value.detail == _DOWN

    class Denied:
        def invoke_agent_runtime(self, **kwargs):
            raise ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "no"}},
                "InvokeAgentRuntime",
            )

    monkeypatch.setattr(agent_service.boto3, "client", lambda *args, **kwargs: Denied())
    with pytest.raises(HTTPException) as denied:
        agent_service.send({"operation": "health"})
    assert denied.value.detail == _DOWN

    class Slow:
        def invoke_agent_runtime(self, **kwargs):
            raise ReadTimeoutError(
                endpoint_url="https://bedrock-agentcore.us-east-1.amazonaws.com"
            )

    monkeypatch.setattr(agent_service.boto3, "client", lambda *args, **kwargs: Slow())
    with pytest.raises(HTTPException) as slow:
        agent_service.send({"operation": "health"})
    assert slow.value.detail == _RELOAD
