"""Customer memory: what is saved, what is skipped, and what a search returns."""

import json
import logging

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import ToolException

from agent import graph
from agent.memory import claim_note
from agent.routing import bound, reset_route, set_route
from agent.screen import Screening
from agent.tests.conftest import calculation, decision, stub
from agent.tools import search_memory


class Memory:
    """A stand-in store. It keeps the events a real memory would."""

    def __init__(self, found=None, fail_put=False, fail_search=False):
        self.saved = []
        self.found = found or []
        self.fail_put = fail_put
        self.fail_search = fail_search
        self.queries = []

    def put(self, namespace, key, value):
        if self.fail_put:
            raise RuntimeError("memory is down")
        self.saved.append((namespace, key, value))

    def search(self, namespace, query=None):
        if self.fail_search:
            raise RuntimeError("memory is down")
        self.queries.append((namespace, query))
        return self.found


class Item:
    def __init__(self, namespace, text):
        self.namespace = namespace
        self.value = {"content": text}


def _store(monkeypatch, memory: Memory):
    monkeypatch.setenv("UNDERCOVER_MEMORY_ID", "mem-1")
    monkeypatch.setattr("agent.memory.open_store", lambda memory_id: memory)


def test_a_recorded_decision_saves_both_messages(backend, saver, monkeypatch):
    memory = Memory()
    _store(monkeypatch, memory)
    graph.work(
        "CLM-1003",
        stub(AIMessage(content="Decline."), decision("decline", 0)),
    )
    claim = backend.get("/api/claims/CLM-1003").json()
    assert claim["status"] == "decided"
    customer, claim_id = memory.saved[0][0]
    assert (customer, claim_id) == (claim["customer_id"], "CLM-1003")
    human = memory.saved[0][2]["message"]
    agent = memory.saved[1][2]["message"]
    assert isinstance(human, HumanMessage)
    assert isinstance(agent, AIMessage)
    assert human.content == claim_note(claim)
    assert "Decision: decline" in agent.content
    assert claim["story"] not in human.content
    assert claim["story"] not in agent.content
    assert isinstance(human.content, str)
    assert "documents" not in human.content.lower()


def test_a_sign_off_resume_saves_the_claim(backend, saver, monkeypatch):
    memory = Memory()
    _store(monkeypatch, memory)
    graph.work(
        "CLM-1002",
        stub(
            calculation(1150),
            AIMessage(content="Approve 1150."),
            decision("approve", 1150),
        ),
    )
    assert memory.saved == []
    signed = backend.post("/api/claims/CLM-1002/sign-off")
    assert graph.resume(signed.json(), stub()) is True
    assert memory.saved
    claim = backend.get("/api/claims/CLM-1002").json()
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 1150


def test_a_referral_and_a_copy_and_no_memory_save_nothing(backend, saver, monkeypatch):
    memory = Memory()
    _store(monkeypatch, memory)
    graph.work(
        "CLM-1001",
        stub(AIMessage(content="must not run")),
        screen=lambda _text: Screening(reason="Hidden.", instructions_found=True),
    )
    assert memory.saved == []
    compiled = graph.claim_graph(stub())
    assert "search_memory" not in [tool.name for tool in bound(compiled).model_tools]
    monkeypatch.delenv("UNDERCOVER_MEMORY_ID", raising=False)
    quiet = graph.claim_graph(stub(), claim_id="CLM-1002")
    assert "search_memory" not in [tool.name for tool in bound(quiet).model_tools]


def test_a_search_stays_with_this_customer(backend, saver, monkeypatch):
    memory = Memory(
        found=[
            Item(("CUS-3001", "CLM-1001"), "This claim's own summary."),
            Item(("CUS-3001", "CLM-0900"), "An earlier delay in Lisbon."),
            Item(("CUS-9999", "CLM-0901"), "Another customer's trip."),
        ]
    )
    _store(monkeypatch, memory)
    compiled = graph.claim_graph(stub(), claim_id="CLM-1001")
    token = set_route(bound(compiled))
    try:
        text = search_memory.invoke(
            {
                "query": "earlier delay",
                "claim_id": "CLM-1001",
                "customer_id": "CUS-3001",
            }
        )
    finally:
        reset_route(token)
    assert json.loads(text) == ["An earlier delay in Lisbon."]
    assert memory.queries == [(("customers", "CUS-3001"), "earlier delay")]


def test_a_store_error_on_search_is_a_refusal_and_save_keeps_the_decision(
    backend, saver, monkeypatch, caplog
):
    memory = Memory(fail_search=True)
    _store(monkeypatch, memory)
    compiled = graph.claim_graph(stub(), claim_id="CLM-1001")
    token = set_route(bound(compiled))
    try:
        try:
            search_memory.invoke(
                {"query": "delay", "claim_id": "CLM-1001", "customer_id": "CUS-3001"}
            )
            refused = False
        except ToolException as exc:
            refused = "refused" in graph.refusal(exc).lower()
    finally:
        reset_route(token)
    assert refused
    broken = Memory(fail_put=True)
    _store(monkeypatch, broken)
    with caplog.at_level(logging.WARNING):
        line, _todo = graph.work(
            "CLM-1004",
            stub(AIMessage(content="Decline."), decision("decline", 0)),
        )
    assert line == "CLM-1004 decline $0.00"
    assert "memory" in caplog.text.lower()


def test_an_evaluation_graph_has_no_memory_tool(backend, saver, monkeypatch):
    memory = Memory()
    _store(monkeypatch, memory)
    created = backend.post(
        "/api/runs",
        json={
            "kind": "evaluation",
            "n": 5,
            "set_name": "queue",
            "scope": "tiny",
            "model": "openai/gpt-6-luna",
            "reasoning": "low",
        },
    ).json()
    copy_id = created["claim_ids"][0]
    copy = graph.claim_graph(stub(), claim_id=copy_id)
    queue = graph.claim_graph(stub(), claim_id="CLM-1001")
    copy_names = [tool.name for tool in bound(copy).model_tools]
    queue_names = [tool.name for tool in bound(queue).model_tools]
    assert "search_memory" not in copy_names
    assert "search_memory" in queue_names
    graph.work(
        copy_id,
        stub(AIMessage(content="Decline."), decision("decline", 0)),
    )
    assert memory.saved == []
