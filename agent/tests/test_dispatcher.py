import threading
import time

from langchain_core.exceptions import ModelRateLimitError
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import RetryPolicy
from sqlalchemy import update

from agent import dispatcher, graph
from agent.tests.conftest import StubModel, call, decision, stub
from backend.db import claims
from backend.runs import _saved_run

DISPATCH = {
    "kind": "dispatch",
    "n": 2,
    "set_name": "",
    "scope": "",
    "model": "openai/gpt-6-luna",
    "reasoning": "low",
}
NO_WAIT = RetryPolicy(
    max_attempts=3,
    initial_interval=0,
    max_interval=0,
    jitter=False,
    retry_on=(ModelRateLimitError,),
)
DECLINE = {
    "outcome": "decline",
    "payout": 0,
    "explanation": "Outside the cover.",
    "policy_section": "9. General exclusions",
}


def _run(client) -> str:
    return client.post("/api/runs", json=DISPATCH).json()["run_id"]


def _keep(engine, keep: set[str]) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(claims)
            .where(claims.c.claim_id.not_in(keep))
            .values(status="decided")
        )


def _decline_script(claim_id: str) -> list:
    return [
        call("get_claim", claim_id=claim_id),
        AIMessage(content="Decline."),
        decision("decline", 0),
    ]


def _claim_of(message) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str) and content.startswith("Claim "):
        return content.removeprefix("Claim ")
    return ""


class ByClaim(StubModel):
    """One script for a chosen claim, and another for every other claim."""

    bad_id: str = ""
    bad_script: list = []

    def invoke(self, input, config=None, **kwargs):
        claim_id = ""
        if isinstance(input, list):
            for message in input:
                if isinstance(message, HumanMessage):
                    claim_id = _claim_of(message) or claim_id
        if claim_id == self.bad_id:
            self.calls += 1
            reply = self.bad_script.pop(0)
            if isinstance(reply, BaseException):
                raise reply
            return reply
        return super().invoke(input, config, **kwargs)


def _watch_concurrency(monkeypatch) -> list:
    seen: list[int] = []
    real = dispatcher._invoke

    def wrapped(compiled, state, n: int):
        seen.append(n)
        return real(compiled, state, n)

    monkeypatch.setattr(dispatcher, "_invoke", wrapped)
    return seen


def test_two_at_a_time_finishes_four(monkeypatch, backend, engine):
    seen_n = _watch_concurrency(monkeypatch)
    waiting = [row["claim_id"] for row in backend.get("/api/claims").json()]
    keep = waiting[:4]
    _keep(engine, set(keep))
    current = 0
    peak = 0
    lock = threading.Lock()
    seen: list[str] = []

    def harness(claim_id: str, run_id: str) -> None:
        nonlocal current, peak
        del run_id
        with lock:
            current += 1
            peak = max(peak, current)
        time.sleep(0.05)
        with lock:
            current -= 1
            seen.append(claim_id)
            posted = backend.post(f"/api/claims/{claim_id}/decision", json=DECLINE)
        assert posted.status_code == 200

    dispatcher.dispatch(_run(backend), 2, harness=harness, policy=NO_WAIT)
    assert seen_n[0] == 2
    assert peak == 2
    assert sorted(seen) == sorted(keep)
    for claim_id in keep:
        assert backend.get(f"/api/claims/{claim_id}").json()["status"] == "decided"


def test_every_busy_claim_ends_the_dispatch(backend):
    called: list[str] = []

    def harness(claim_id: str, run_id: str) -> None:
        del run_id
        called.append(claim_id)

    ids = [row["claim_id"] for row in backend.get("/api/claims").json()]
    result = dispatcher.dispatch(
        _run(backend), 2, busy=ids, harness=harness, policy=NO_WAIT
    )
    assert called == []
    assert result["claims"] == []
    assert result["results"] == []


def test_list_is_queue_claims_oldest_first_without_busy(backend, engine):
    with engine.begin() as conn:
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1002")
            .values(status="waiting_for_sign_off")
        )
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1003")
            .values(status="left_for_handler")
        )
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1004")
            .values(status="decided")
        )
    queue = backend.get("/api/claims").json()
    expected = [
        row["claim_id"]
        for row in sorted(
            (
                row
                for row in queue
                if row["status"] in {"waiting", "in_progress"}
                and row["claim_id"] != "CLM-1001"
            ),
            key=lambda row: (row["submitted_on"], row["claim_id"]),
        )
    ]
    called: list[str] = []

    def harness(claim_id: str, run_id: str) -> None:
        del run_id
        called.append(claim_id)
        backend.post(f"/api/claims/{claim_id}/decision", json=DECLINE)

    run_id = _run(backend)
    dispatcher.dispatch(run_id, 25, busy=["CLM-1001"], harness=harness, policy=NO_WAIT)
    assert _saved_run(engine, run_id)["claim_ids"] == expected
    assert sorted(called) == sorted(expected)
    for claim_id in ("CLM-1001", "CLM-1002", "CLM-1003", "CLM-1004"):
        assert claim_id not in called


def test_one_rate_limit_retries_the_same_attempt(backend, engine, saver):
    _keep(engine, {"CLM-1001"})
    model = stub(
        call("get_claim", claim_id="CLM-1001"),
        ModelRateLimitError("slow down"),
        AIMessage(content="Decline."),
        decision("decline", 0),
    )
    calls: list[str] = []

    def harness(claim_id: str, run_id: str):
        calls.append(claim_id)
        return graph.work_claim(claim_id, run_id, model)

    before = backend.get("/api/claims/CLM-1001").json()["thread_id"]
    dispatcher.dispatch(_run(backend), 1, harness=harness, policy=NO_WAIT)
    claim = backend.get("/api/claims/CLM-1001").json()
    assert calls == ["CLM-1001", "CLM-1001"]
    assert claim["status"] == "decided"
    assert claim["decision"]["outcome"] == "decline"
    assert claim["attempts"] == 1
    assert claim["failures"] == 0
    assert claim["thread_id"] is not None
    assert claim["thread_id"] != before


def test_a_lasting_rate_limit_leaves_the_claim_in_progress(backend, engine, saver):
    _keep(engine, {"CLM-1001", "CLM-1005"})
    model = ByClaim(
        messages=iter([]),
        script=_decline_script("CLM-1005"),
        bad_id="CLM-1001",
        bad_script=[
            call("get_claim", claim_id="CLM-1001"),
            *[ModelRateLimitError("slow down") for _ in range(3)],
        ],
    )

    def harness(claim_id: str, run_id: str):
        return graph.work_claim(claim_id, run_id, model)

    result = dispatcher.dispatch(_run(backend), 2, harness=harness, policy=NO_WAIT)
    bad = backend.get("/api/claims/CLM-1001").json()
    good = backend.get("/api/claims/CLM-1005").json()
    assert bad["status"] == "in_progress"
    assert bad["attempts"] == 1
    assert bad["decision"] is None
    assert bad["failures"] == 0
    assert good["status"] == "decided"
    assert {row["status"] for row in result["results"]} >= {"in_progress", "decided"}


def test_a_runtime_error_is_tried_twice_then_left(backend, engine, saver):
    _keep(engine, {"CLM-1004", "CLM-1005"})
    model = ByClaim(
        messages=iter([]),
        script=_decline_script("CLM-1005"),
        bad_id="CLM-1004",
        bad_script=[RuntimeError("model failed") for _ in range(4)],
    )
    calls: list[str] = []

    def harness(claim_id: str, run_id: str):
        calls.append(claim_id)
        return graph.work_claim(claim_id, run_id, model)

    dispatcher.dispatch(_run(backend), 2, harness=harness, policy=NO_WAIT)
    bad = backend.get("/api/claims/CLM-1004").json()
    assert calls.count("CLM-1004") == 2
    assert bad["status"] == "left_for_handler"
    assert backend.get("/api/claims/CLM-1005").json()["status"] == "decided"
