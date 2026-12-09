from contextlib import contextmanager
from typing import Any

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from agent import graph, tools
from agent.screen import Screening


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies, or raises a scripted error."""

    script: list[Any] = []
    calls: int = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def invoke(self, input, config=None, **kwargs):
        self.calls += 1
        reply = self.script.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def stub(*replies: Any) -> StubModel:
    return StubModel(messages=iter([]), script=list(replies))


def call(tool: str, **args: Any) -> AIMessage:
    return AIMessage(
        content="", tool_calls=[{"name": tool, "args": args, "id": f"{tool}-1"}]
    )


def decision(outcome: str, payout: float) -> AIMessage:
    return call(
        "ClaimDecision",
        explanation="The loss is covered under the wording.",
        policy_section="3. Trip Delay",
        outcome=outcome,
        payout=payout,
    )


@pytest.fixture(autouse=True)
def passing_screen(monkeypatch):
    """The claim tests do not call the security check's model."""

    def clear(_text: str) -> Screening:
        return Screening(reason="Nothing to flag.", instructions_found=False)

    monkeypatch.setattr(graph, "screen_claim", clear)


@pytest.fixture
def backend(monkeypatch, client):
    @contextmanager
    def fake_backend():
        yield client

    monkeypatch.setattr(tools, "backend", fake_backend)
    return client


@pytest.fixture
def saver(monkeypatch) -> InMemorySaver:
    memory = InMemorySaver()
    monkeypatch.setattr(graph, "checkpointer", lambda: memory)
    return memory
