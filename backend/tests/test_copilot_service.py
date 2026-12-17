"""The app's two ways of calling the Copilot."""

from __future__ import annotations

import json
import logging
from http import HTTPStatus
from typing import Any, cast

import httpx
import pytest
from botocore.exceptions import ClientError
from fastapi import HTTPException

from backend import copilot_service

SIGN_IN = "handler-token"

_SEND = copilot_service.send


@pytest.fixture(autouse=True)
def restore_send(monkeypatch):
    monkeypatch.setattr(copilot_service, "send", _SEND)


class _Body:
    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    def read(self) -> bytes:
        return self.raw


def test_the_laptop_route_sends_the_handler_and_never_the_key(monkeypatch):
    seen: dict[str, object] = {}

    def post(url, json=None, headers=None, timeout=None):
        seen["url"] = url
        seen["json"] = json
        seen["headers"] = headers
        seen["timeout"] = timeout
        return httpx.Response(200, json={"accepted": True})

    monkeypatch.setattr(copilot_service.httpx, "post", post)
    copilot_service.start_turn("copilot-abc", "turn-1", "Hello", SIGN_IN)
    assert seen["url"] == "http://127.0.0.1:9/invocations"
    assert seen["headers"] == {"Authorization": f"Bearer {SIGN_IN}"}
    payload = seen["json"]
    assert isinstance(payload, dict)
    assert payload["token"] == SIGN_IN
    assert payload["operation"] == "turn"
    assert "X-API-Key" not in str(seen["headers"])
    assert seen["timeout"] == 10


def test_the_runtime_route_uses_the_conversation_as_the_session(monkeypatch):
    seen: dict[str, object] = {}

    class Client:
        def invoke_agent_runtime(self, **kwargs):
            seen["kwargs"] = kwargs
            return {"response": _Body(b'{"accepted": true}'), "statusCode": 200}

    def factory(name, **kwargs):
        seen["name"] = name
        seen["config"] = kwargs["config"]
        return Client()

    monkeypatch.setenv(
        "UNDERCOVER_COPILOT_RUNTIME",
        "arn:aws:bedrock-agentcore:us-east-1:1:runtime/copilot",
    )
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setattr(copilot_service.boto3, "client", factory)
    copilot_service.start_turn("copilot-abc", "turn-1", "Hello", SIGN_IN)
    sent = seen["kwargs"]
    assert isinstance(sent, dict)
    assert seen["name"] == "bedrock-agentcore"
    assert sent["runtimeSessionId"] == "copilot-abc"
    assert "Authorization" not in sent
    body = json.loads(sent["payload"])
    assert body["token"] == SIGN_IN
    assert body["conversation_id"] == "copilot-abc"
    config = cast(Any, seen["config"])
    assert config.retries["total_max_attempts"] == 1


def test_a_runtime_conflict_is_retried_and_another_error_is_not(monkeypatch, caplog):
    monkeypatch.setenv(
        "UNDERCOVER_COPILOT_RUNTIME",
        "arn:aws:bedrock-agentcore:us-east-1:1:runtime/copilot",
    )
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setattr(copilot_service.time, "sleep", lambda seconds: None)
    calls = {"n": 0}

    class ConflictThenOk:
        def invoke_agent_runtime(self, **kwargs):
            calls["n"] += 1
            if calls["n"] < 3:
                raise ClientError(
                    {"Error": {"Code": "ConflictException", "Message": "busy"}},
                    "InvokeAgentRuntime",
                )
            return {"response": _Body(b'{"accepted": true}'), "statusCode": 200}

    monkeypatch.setattr(
        copilot_service.boto3, "client", lambda *args, **kwargs: ConflictThenOk()
    )
    with caplog.at_level(logging.WARNING):
        copilot_service.start_turn("copilot-abc", "turn-1", "Hello", "secret-token")
    assert calls["n"] == 3
    assert "secret-token" not in caplog.text

    class Denied:
        def invoke_agent_runtime(self, **kwargs):
            calls["denied"] = calls.get("denied", 0) + 1
            raise ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "no"}},
                "InvokeAgentRuntime",
            )

    monkeypatch.setattr(
        copilot_service.boto3, "client", lambda *args, **kwargs: Denied()
    )
    with caplog.at_level(logging.WARNING), pytest.raises(HTTPException) as denied:
        copilot_service.resume_turn("copilot-abc", "turn-1", True, "secret-token")
    assert denied.value.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert calls["denied"] == 1
    assert "secret-token" not in caplog.text
