from contextlib import contextmanager
from typing import Any

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import ToolException
from langgraph.checkpoint.memory import InMemorySaver

import agent.client as client_module
from agent import graph, tools
from agent.screen import Screening
from context import library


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


def calculation(payout: float, deductible: float = 50) -> AIMessage:
    """The recipe the suites use: one medical expense, plus the plan deductible."""
    return call(
        "calculate_payout",
        benefit="emergency_medical",
        lines=[
            {
                "description": "Emergency care",
                "amount": payout + deductible,
                "quantity": 1,
                "kind": "expense",
                "nights": 0,
                "hours": 0,
            }
        ],
        paid_by_others=0,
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
def context_stand_in(monkeypatch):
    """Context answers come from the files, without a running MCP server."""

    def invoke(_url: str, operation: str, arguments: dict) -> str:
        try:
            return str(getattr(library, operation)(**arguments))
        except ValueError as exc:
            raise ToolException(str(exc)) from exc

    monkeypatch.setattr("agent.direct.invoke_context", invoke)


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

    monkeypatch.setattr(client_module, "backend", fake_backend)
    monkeypatch.setattr(tools, "backend", fake_backend)
    return client


@pytest.fixture
def saver(monkeypatch) -> InMemorySaver:
    memory = InMemorySaver()
    monkeypatch.setattr(graph, "checkpointer", lambda: memory)
    return memory
