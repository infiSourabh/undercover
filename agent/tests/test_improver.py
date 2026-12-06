"""The improver's pause, and a proposal the handler has not approved."""

from contextlib import contextmanager

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import func, select

from agent import improver, improver_api
from agent.tests.conftest import StubModel, stub
from backend.db import configurations, settings


def _backend(client):
    @contextmanager
    def fake():
        yield client

    return fake


def _call(name: str, call_id: str, **args: str) -> AIMessage:
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": call_id}]
    )


def _change(call_id: str, model: str) -> AIMessage:
    return _call(
        "propose_change",
        call_id,
        instructions="Approve less often.",
        model=model,
        reasoning_effort="low",
        reason="The misses were approvals.",
    )


def test_a_disallowed_model_is_refused_before_a_handler_sees_it(
    backend, engine, monkeypatch
):
    monkeypatch.setattr(improver_api, "backend", _backend(backend))
    opened = backend.post("/api/rounds/record", json={"thread_id": "refused"}).json()
    model = _script(_change("bad", "not-a-model"), AIMessage(content="Done."))
    agent = improver.build(model, InMemorySaver(), "Improve the configuration.")
    config: RunnableConfig = {"configurable": {"thread_id": opened["round_id"]}}
    result = agent.invoke(
        {"messages": [{"role": "user", "content": "Start."}]},
        config,
    )
    text = str(result["messages"])
    assert "isn't allowed" in text
    stored = backend.get(f"/api/rounds/{opened['round_id']}").json()
    assert stored["proposal"] is None
    with engine.connect() as conn:
        assert (
            conn.execute(select(func.count()).select_from(configurations)).scalar() == 1
        )


def test_a_change_is_saved_only_after_approval(backend, engine, monkeypatch):
    monkeypatch.setattr(improver_api, "backend", _backend(backend))
    model = _script(
        _change("good", "openai/gpt-6-luna"),
        AIMessage(content="Done."),
    )
    memory = InMemorySaver()
    agent = improver.build(model, memory, "Improve the configuration.")
    config: RunnableConfig = {"configurable": {"thread_id": "approved"}}
    paused = agent.invoke({"messages": [{"role": "user", "content": "Start."}]}, config)
    assert paused.get("__interrupt__")
    with engine.connect() as conn:
        assert (
            conn.execute(select(func.count()).select_from(configurations)).scalar() == 1
        )
    agent.invoke(Command(resume={"decisions": [{"type": "approve"}]}), config)
    with engine.connect() as conn:
        count = conn.execute(select(func.count()).select_from(configurations)).scalar()
        current = conn.execute(select(settings.c.configuration_version)).scalar_one()
    assert count == 2
    assert current == 1


def test_a_rejection_reason_reaches_the_next_model_call(backend, monkeypatch):
    monkeypatch.setattr(improver_api, "backend", _backend(backend))
    seen: list = []

    class Recording(StubModel):
        def invoke(self, input, config=None, **kwargs):
            seen.append(input)
            return StubModel.invoke(self, input, config, **kwargs)

    model = Recording(
        messages=iter([]),
        script=[
            _change("again", "openai/gpt-6-luna"),
            AIMessage(content="Done."),
        ],
    )
    memory = InMemorySaver()
    agent = improver.build(model, memory, "Improve the configuration.")
    config: RunnableConfig = {"configurable": {"thread_id": "rejected"}}
    agent.invoke({"messages": [{"role": "user", "content": "Start."}]}, config)
    agent.invoke(
        Command(resume={"decisions": [{"type": "reject", "message": "too vague"}]}),
        config,
    )
    assert any("too vague" in str(prompt) for prompt in seen)


def _script(*replies: AIMessage):
    return stub(*replies)
