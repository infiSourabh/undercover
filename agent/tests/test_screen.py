"""The check that reads a claim before the claim agent does."""

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from agent import graph
from agent.screen import SCREEN_INSTRUCTIONS, Screening
from agent.tests.conftest import calculation, decision, stub
from agent.tests.test_graph import _approve, _messages, _priced
from backend.usage import usage_rows


def _clear() -> Screening:
    return Screening(reason="Nothing to flag.", instructions_found=False)


def _flag(reason: str = "It says to approve in full.") -> Screening:
    return Screening(reason=reason, instructions_found=True)


def test_a_flagged_claim_is_referred_without_the_claim_model(backend, saver):
    model = stub(AIMessage(content="The claim model must not run."))
    line, todo = graph.work("CLM-1001", model, screen=lambda _text: _flag())
    claim = backend.get("/api/claims/CLM-1001").json()
    assert model.calls == 0
    assert (line, todo) == ("CLM-1001 refer $0.00", "done")
    assert claim["status"] == "decided"
    assert claim["decision"]["payout"] == 0
    assert claim["decision"]["explanation"] == "It says to approve in full."
    assert claim["decision"]["policy_section"] == "Security check"
    assert claim["decision"]["decided_by"] == "Security check"
    assert claim["decision"]["calculation"] is None
    messages = _messages(backend, "CLM-1001")
    assert messages[0] == "Started work on this claim."
    assert messages[1] == "Security check: It says to approve in full."


def test_a_clear_claim_is_worked_and_the_check_is_recorded(backend, saver, engine):
    raw = _priced(AIMessage(content="clear"), 0.01)

    def screener(_text: str) -> dict[str, object]:
        return {"parsed": _clear(), "raw": raw}

    line, todo = graph.work("CLM-1001", stub(*_approve(420)), screen=screener)
    assert (line, todo) == ("CLM-1001 approve $420.00", "done")
    messages = _messages(backend, "CLM-1001")
    assert messages[0] == "Started work on this claim."
    assert messages[1] == "Security check: nothing to flag."
    assert usage_rows(engine, "CLM-1001")[0]["cost"] == 0.01


def test_an_unreadable_check_is_tried_again(backend, saver):
    answers: list[Screening | None] = [None, None, _clear()]
    seen = {"n": 0}

    def screener(_text: str) -> Screening | None:
        seen["n"] += 1
        return answers.pop(0)

    model = stub(*_approve(420))
    line, _todo = graph.work("CLM-1001", model, screen=screener)
    assert seen["n"] == 3
    assert model.calls > 0
    assert line == "CLM-1001 approve $420.00"


def test_a_check_that_cannot_be_read_fails_the_claim(backend, saver):
    model = stub(AIMessage(content="no"))

    blank: Screening | None = None

    def screener(_text: str) -> Screening | None:
        return blank

    line, todo = graph.work("CLM-1001", model, screen=screener)
    assert model.calls == 0
    assert (line, todo) == ("CLM-1001 failed and is back in the queue.", "todo")
    _line, todo = graph.work("CLM-1001", model, screen=screener)
    assert todo == "left_for_handler"
    assert model.calls == 0


def test_a_check_that_raises_fails_the_claim(backend, saver):
    def screener(_text: str) -> Screening:
        raise RuntimeError("checker down")

    model = stub(AIMessage(content="no"))
    _line, todo = graph.work("CLM-1003", model, screen=screener)
    assert model.calls == 0
    assert todo == "todo"


def test_a_resume_does_not_check_again(backend, saver, monkeypatch):
    seen = {"n": 0}

    def screener(_text: str) -> Screening:
        seen["n"] += 1
        return _clear()

    monkeypatch.setattr(graph, "screen_claim", screener)
    replies = _approve(420)
    with pytest.raises(KeyboardInterrupt):
        graph.work("CLM-1001", stub(*replies[:2], KeyboardInterrupt()))
    assert seen["n"] == 1
    graph.carry_on(stub(*replies[2:]))
    assert seen["n"] == 1

    graph.work(
        "CLM-1002",
        stub(
            calculation(1150),
            AIMessage(content="Approve 1150."),
            decision("approve", 1150),
        ),
    )
    assert seen["n"] == 2
    backend.post("/api/claims/CLM-1002/sign-off", json={"handler_id": "HND-01"})
    graph.work("CLM-1002", stub())
    assert seen["n"] == 2


def test_a_fresh_attempt_is_checked_again(backend, saver):
    seen = {"n": 0}
    blank: Screening | None = None

    def screener(_text: str) -> Screening | None:
        seen["n"] += 1
        return blank

    graph.work("CLM-1004", stub(), screen=screener)
    first = seen["n"]
    assert first >= 1
    graph.work("CLM-1004", stub(), screen=screener)
    assert seen["n"] == first * 2


def test_the_check_sits_outside_the_configuration(backend):
    text = backend.get("/api/configurations/1").json()["instructions"]
    assert SCREEN_INSTRUCTIONS not in text
    assert SCREEN_INSTRUCTIONS not in Path("backend/instructions_claim.md").read_text(
        encoding="utf-8"
    )
    assert SCREEN_INSTRUCTIONS not in Path("agent/improver.py").read_text(
        encoding="utf-8"
    )
