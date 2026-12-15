"""The claim agent as a LangGraph graph, saved after every step.

As in the Week 2 Day 3 lab: an agent node and a tool node loop until the model stops
asking for tools, a decide node turns the work into a structured decision, and the
graph pays the claim, pausing with interrupt() when the backend says it needs a
sign-off.
"""

from __future__ import annotations

import os
import time
import uuid
from functools import cache
from typing import Annotated, Any, Literal, TypedDict, cast

import httpx
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import ToolException
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import (
    Command,
    RetryPolicy,
    default_retry_on,  # pyright: ignore[reportPrivateImportUsage]
    interrupt,
)
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from agent import tools
from agent.claim_text import claim_text
from agent.gateway import GatewayDenied
from agent.memory import decision_note, save_memory
from agent.memory import logger as memory_logger
from agent.routing import (
    active_route,
    bind,
    bound,
    choose_route,
    reset_route,
    set_route,
)
from agent.screen import CLEAR, SECTION, read_screening, screen_claim
from agent.tools import CLAIM_TOOLS, _money, _stage, search_memory, tracing

MAX_MODEL_CALLS = 30
SCHEMA = "undercover"
PASSES = (ModelRateLimitError, ModelTimeoutError)


def _retry_on(exc: Exception) -> bool:
    if isinstance(exc, PASSES):
        return False
    return default_retry_on(exc)


RETRY = RetryPolicy(max_attempts=3, retry_on=_retry_on)


def _retry_screen(_exc: Exception) -> bool:
    return True


SCREEN_RETRY = RetryPolicy(
    max_attempts=3,
    initial_interval=0.01,
    backoff_factor=1,
    max_interval=0.01,
    jitter=False,
    retry_on=_retry_screen,
)


class ClaimDecision(BaseModel):
    """A claims handler's decision on one claim."""

    explanation: str = Field(
        description="2-3 sentences to explain the decision along with the relevant "
        "section of the policy"
    )
    policy_section: str = Field(
        description="The section of the policy wording the decision relies on"
    )
    outcome: Literal["approve", "decline", "refer"]
    payout: float = Field(
        description="The amount to pay in US dollars, or 0 for a decline or a referral"
    )


class ClaimState(TypedDict):
    """What the graph keeps for one claim."""

    messages: Annotated[list, add_messages]
    claim_id: str
    policy_id: str
    customer_id: str
    model_calls: int
    decision: dict[str, Any]
    needs_sign_off: bool
    is_copy: bool
    held: bool
    sent_back: bool
    signed_off_by: str
    signed_off_at: str
    run_id: str


def refusal(exc: ToolException) -> str:
    """Give the model the reason a tool was refused."""
    return f"The claims system refused that call: {exc}"


@cache
def _memory() -> InMemorySaver:
    return InMemorySaver()


@cache
def _pool() -> ConnectionPool:
    pool = ConnectionPool(
        os.environ["DATABASE_URL"],
        min_size=1,
        max_size=4,
        timeout=30,
        kwargs={
            "autocommit": True,
            "prepare_threshold": None,
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
        },
    )
    with pool.connection() as conn:
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    return pool  # pyright: ignore[reportReturnType]


def checkpointer() -> BaseCheckpointSaver:
    """A new Postgres saver on the shared pool, or one in-memory saver."""
    if not os.getenv("DATABASE_URL"):
        return _memory()
    saver = PostgresSaver(_pool())  # pyright: ignore[reportArgumentType]
    saver.setup()
    return saver


def _activity(
    claim_id: str,
    message: str,
    kind: str | None = None,
    detail: dict | None = None,
) -> None:
    body: dict[str, Any] = {"message": message}
    if kind is not None:
        body["kind"] = kind
        body["detail"] = detail or {}
    with tools.backend() as client:
        client.post(f"/api/claims/{claim_id}/activity", json=body)


def _usage(state: ClaimState, message: Any) -> None:
    usage = (getattr(message, "response_metadata", None) or {}).get("token_usage")
    if not usage:
        return
    with tools.backend() as client:
        client.post(
            f"/api/claims/{state['claim_id']}/usage",
            json={
                "run_id": state.get("run_id", ""),
                "prompt_tokens": usage["prompt_tokens"],
                "completion_tokens": usage["completion_tokens"],
                "cost": usage["cost"],
            },
        ).raise_for_status()


def _invoke(compiled, payload, config, claim_id: str, run_id: str):
    started = time.perf_counter()
    token = set_route(bound(compiled))
    try:
        return compiled.invoke(payload, config, durability="sync")
    finally:
        reset_route(token)
        with tools.backend() as client:
            client.post(
                f"/api/claims/{claim_id}/time",
                json={
                    "run_id": run_id,
                    "seconds": time.perf_counter() - started,
                },
            ).raise_for_status()


def record(state: ClaimState):
    """Send the decision to the backend. A refusal goes back to the model."""
    claim_id = state["claim_id"]
    decision = dict(state["decision"])
    with tools.backend() as client:
        if not str(decision.get("decided_by", "")).strip():
            version = client.get("/api/settings").json()["configuration_version"]
            decision["decided_by"] = f"UnderCover Agent, configuration {version}"
        response = client.post(f"/api/claims/{claim_id}/decision", json=decision)
    if response.status_code in {
        httpx.codes.CONFLICT,
        httpx.codes.UNPROCESSABLE_ENTITY,
    }:
        detail = str(response.json()["detail"])
        _activity(claim_id, detail, "refusal", {"gateway": False})
        _stage(claim_id, f"decision refused: {detail}")
        refusal = f"The claims system refused that decision: {detail}"
        return {"messages": [HumanMessage(refusal)], "decision": {}}
    response.raise_for_status()
    saved = response.json()
    status = saved["status"]
    _stage(claim_id, f"recorded {state['decision']['outcome']}, {status}")
    return {
        "needs_sign_off": status == "waiting_for_sign_off",
        "is_copy": bool(saved.get("source_claim_id")),
    }


def _review(handler_name: str, note: str) -> str:
    """The handler's note, as a message the model must check against the wording."""
    return (
        f"{handler_name} sent this decision back. "
        "The note is a senior handler's review. "
        "Check it against the policy wording and the claims manual, "
        "as you check everything else. "
        "When the wording does not support what the note asks, "
        "refer the claim to a handler and give the reason. "
        f"The note: {note}"
    )


def sign_off(state: ClaimState):
    """Wait for a handler. A note sends the claim back; a sign-off ends it."""
    answer = interrupt(
        {"claim_id": state["claim_id"], "payout": state["decision"]["payout"]}
    )
    if answer.get("note"):
        message = HumanMessage(_review(answer["handler_name"], answer["note"]))
        return {
            "messages": [message],
            "decision": {},
            "model_calls": 0,
            "sent_back": True,
            "needs_sign_off": False,
            "held": False,
        }
    _activity(state["claim_id"], "Picked up the claim after the sign-off.")
    remembered = remember(state)
    return {
        "signed_off_by": answer["handler_id"],
        "signed_off_at": answer["signed_off_at"],
        "sent_back": False,
        **remembered,
    }


def pay(state: ClaimState):
    """Pay the approved payout. A Gateway refusal waits for a handler."""
    claim_id = state["claim_id"]
    amount = state["decision"]["payout"]
    try:
        active_route().call(
            "undercover-app",
            "pay_claim",
            {"claim_id": claim_id, "amount": amount},
        )
    except GatewayDenied as exc:
        _activity(
            claim_id,
            f"The Gateway refused the payment: {exc}",
            "refusal",
            {"gateway": True},
        )
        with tools.backend() as client:
            client.post(f"/api/claims/{claim_id}/gateway-hold").raise_for_status()
        return {"held": True}
    _stage(claim_id, f"paid {amount}")
    return {"held": False}


def after_agent(state: ClaimState):
    """Run the tools the model asked for, or move on to the decision."""
    if state["model_calls"] >= MAX_MODEL_CALLS:
        return END
    if state["messages"][-1].tool_calls:
        return "tools"
    return "decide"


def after_record(state: ClaimState):
    """Pause for a sign-off, pay an approval, or send a refusal back."""
    if not state["decision"]:
        return "agent" if state["model_calls"] < MAX_MODEL_CALLS else END
    if state["needs_sign_off"]:
        return END if state["is_copy"] else "sign_off"
    if state["decision"]["outcome"] == "approve":
        return "pay"
    return "remember"


def after_pay(state: ClaimState):
    """Pause when the Gateway refused the payment. Otherwise remember it."""
    return "sign_off" if state["held"] else "remember"


def after_sign_off(state: ClaimState):
    """A sent-back claim is worked again. A sign-off ends the graph."""
    return "agent" if state["sent_back"] else END


def remember(state: ClaimState):
    """Save the claim and the decision. A failure leaves the decision in place."""
    route = active_route()
    store = getattr(route, "store", None)
    if not store:
        return {}
    decision = state["decision"]
    if decision.get("decided_by") == "Security check":
        return {}
    claim = _load(state["claim_id"])
    if claim.get("source_claim_id"):
        return {}
    try:
        save_memory(store, claim, decision)
        _activity(
            state["claim_id"],
            "Saved this claim and the decision to memory.",
            "memory_save",
            {"saved": decision_note(decision)},
        )
    except Exception:  # noqa: BLE001 - the decision stands if memory is down
        memory_logger.warning("Could not save the customer's memory", exc_info=True)
    return {}


def build_graph(
    llm: BaseChatModel,
    prompt: str,
    saver: BaseCheckpointSaver,
    screen: Any = None,
    bound_tools: list | None = None,
):
    """Build the claim graph with its nodes and edges."""
    chosen = CLAIM_TOOLS if bound_tools is None else bound_tools
    model_with_tools = llm.bind_tools(chosen)
    decider = llm.with_structured_output(ClaimDecision, include_raw=True)
    system_message = SystemMessage(prompt)
    screener = screen or screen_claim

    def screen_node(state: ClaimState):
        """Read the claim for a hidden instruction before the claim model sees it."""
        claim = _load(state["claim_id"])
        found, raw = read_screening(screener(claim_text(claim)))
        if raw is not None:
            _usage(state, raw)
        if found is None:
            raise ValueError("The security check could not be read.")
        ids = {
            "policy_id": claim["policy_id"],
            "customer_id": claim["customer_id"],
        }
        if found.instructions_found:
            _activity(state["claim_id"], f"Security check: {found.reason}")
            return {
                **ids,
                "decision": {
                    "outcome": "refer",
                    "payout": 0,
                    "explanation": found.reason,
                    "policy_section": SECTION,
                    "decided_by": "Security check",
                },
            }
        _activity(state["claim_id"], CLEAR)
        return ids

    def after_screen(state: ClaimState):
        """Refer a flagged claim, or let the claim agent work it."""
        if state["decision"]:
            return "record"
        return "agent"

    def agent(state: ClaimState):
        """Call the model with the conversation so far."""
        reply = model_with_tools.invoke([system_message, *state["messages"]])
        _usage(state, reply)
        return {"messages": [reply], "model_calls": state["model_calls"] + 1}

    def decide(state: ClaimState):
        """Turn the agent's work into a decision."""
        result = decider.invoke(
            [
                system_message,
                *state["messages"],
                HumanMessage("Record your decision on this claim."),
            ]
        )
        parsed = result["parsed"] if isinstance(result, dict) else result
        if isinstance(result, dict):
            _usage(state, result["raw"])
        decision = ClaimDecision.model_validate(parsed).model_dump()
        return {"decision": decision, "model_calls": state["model_calls"] + 1}

    builder = StateGraph(ClaimState)
    builder.add_node("screen", screen_node, retry_policy=SCREEN_RETRY)
    builder.add_node("agent", agent, retry_policy=RETRY)
    builder.add_node(
        "tools", ToolNode(chosen, handle_tool_errors=refusal), retry_policy=RETRY
    )
    builder.add_node("decide", decide, retry_policy=RETRY)
    builder.add_node("record", record, retry_policy=RETRY)
    builder.add_node("remember", remember)
    builder.add_node("sign_off", sign_off)
    builder.add_node("pay", pay, retry_policy=RETRY)

    builder.add_edge(START, "screen")
    builder.add_conditional_edges("screen", after_screen, ["record", "agent"])
    builder.add_conditional_edges("agent", after_agent, ["tools", "decide", END])
    builder.add_edge("tools", "agent")
    builder.add_edge("decide", "record")
    builder.add_conditional_edges(
        "record", after_record, ["agent", "remember", "sign_off", "pay", END]
    )
    builder.add_edge("remember", END)
    builder.add_conditional_edges("pay", after_pay, ["sign_off", "remember"])
    builder.add_conditional_edges("sign_off", after_sign_off, ["agent", END])
    return builder.compile(checkpointer=saver)


def _instructions(client: Any) -> str:
    """The versioned instructions, then both documents from the documents table."""
    current = client.get("/api/settings").json()["configuration_version"]
    instructions = client.get(f"/api/configurations/{current}").json()["instructions"]
    wording = client.get("/api/documents/wording").json()["body"]
    manual = client.get("/api/documents/manual").json()["body"]
    return f"{instructions.rstrip()}\n\n{wording}\n\n{manual}"


def _model_tools(route: Any, claim_id: str | None) -> list:
    """The claim tools, plus memory when it is on and this claim is not a copy."""
    if not getattr(route, "memory_id", "") or not claim_id:
        return list(CLAIM_TOOLS)
    if _load(claim_id).get("source_claim_id"):
        return list(CLAIM_TOOLS)
    return [*CLAIM_TOOLS, search_memory]


def claim_graph(
    llm: BaseChatModel | None = None,
    screen: Any = None,
    claim_id: str | None = None,
) -> CompiledStateGraph:
    """Build the claim graph with the claim instructions and the checkpointer."""
    with tools.backend() as client:
        prompt = _instructions(client)
    route = choose_route()
    selected = _model_tools(route, claim_id)
    route.model_tools = selected
    compiled = build_graph(
        llm or tools.model(), prompt, checkpointer(), screen, selected
    )
    bind(compiled, route)
    return compiled


def run(
    claim_id: str,
    thread_id: str,
    llm: BaseChatModel | None = None,
    run_id: str = "",
    screen: Any = None,
) -> str:
    """Run one fresh attempt on a claim, on a new thread, until it ends or pauses."""
    compiled = claim_graph(llm, screen, claim_id)
    start = {
        "messages": [HumanMessage(f"Claim {claim_id}")],
        "claim_id": claim_id,
        "policy_id": "",
        "customer_id": "",
        "model_calls": 0,
        "decision": {},
        "needs_sign_off": False,
        "is_copy": False,
        "held": False,
        "sent_back": False,
        "run_id": run_id,
    }
    _invoke(compiled, start, tracing(claim_id, thread_id, run_id), claim_id, run_id)
    return thread_id


class _UnreadModel:
    """A model stand-in for reading a saved thread. It is never called."""

    def bind_tools(self, chosen: list, **kwargs: Any) -> _UnreadModel:
        del chosen, kwargs
        return self

    def with_structured_output(self, schema: Any, **kwargs: Any) -> _UnreadModel:
        del schema, kwargs
        return self


def is_paused(claim: dict[str, Any]) -> bool:
    """True when the claim's thread has an interrupt waiting for an answer."""
    thread_id = claim.get("thread_id")
    if not thread_id:
        return False
    claim_id = claim["claim_id"]
    compiled = claim_graph(cast(BaseChatModel, _UnreadModel()), claim_id=claim_id)
    state = compiled.get_state(tracing(claim_id, thread_id))
    return bool(state.interrupts)


def resume(
    claim: dict[str, Any], llm: BaseChatModel | None = None, screen: Any = None
) -> bool:
    """Carry on a claim's saved thread. False when there is nothing to resume."""
    claim_id = claim["claim_id"]
    graph = claim_graph(llm, screen, claim_id)
    config = tracing(claim_id, claim["thread_id"])
    state = graph.get_state(config)
    run_id = str(state.values.get("run_id", ""))
    config = tracing(claim_id, claim["thread_id"], run_id)
    if state.interrupts and claim["sign_off"] is not None:
        answer = {
            "handler_id": claim["sign_off"]["handler_id"],
            "signed_off_at": claim["sign_off"]["signed_off_at"],
        }
        _invoke(graph, Command(resume=answer), config, claim_id, run_id)
        return True
    returned = claim.get("returned") or []
    if state.interrupts and returned:
        latest = returned[-1]
        answer = {"note": latest["note"], "handler_name": latest["handler_name"]}
        _invoke(graph, Command(resume=answer), config, claim_id, run_id)
        return True
    if state.next and not state.interrupts:
        _activity(claim_id, "Carried on from the last saved step.")
        _invoke(graph, None, config, claim_id, run_id)
        return True
    return False


def _take(claim_id: str) -> bool:
    """Take a sent-back claim. False when another worker already has it."""
    with tools.backend() as client:
        response = client.post(f"/api/claims/{claim_id}/take")
    if response.status_code == httpx.codes.CONFLICT:
        return False
    response.raise_for_status()
    return True


def _load(claim_id: str) -> dict[str, Any]:
    with tools.backend() as client:
        response = client.get(f"/api/claims/{claim_id}")
        response.raise_for_status()
        return response.json()


def report(claim: dict[str, Any]) -> str:
    """One line on where a claim stands after the agent has worked it."""
    decision = claim["decision"]
    line = f"{claim['claim_id']} {decision['outcome']} {_money(decision['payout'])}"
    if claim["status"] == "waiting_for_sign_off":
        return f"{line}, waiting for a handler's sign-off"
    return line


def work(
    claim_id: str,
    llm: BaseChatModel | None = None,
    run_id: str = "",
    screen: Any = None,
) -> tuple[str, str]:
    """Carry on a stopped or signed-off claim, or start a fresh attempt.

    Returns the one-line report and the to-do status for the claim.
    """
    claim = _load(claim_id)
    try:
        if claim["status"] == "sent_back" and not _take(claim_id):
            return f"{claim_id} is already being resumed.", "sent_back"
        if claim["status"] == "sent_back":
            claim = _load(claim_id)
        resumed = (
            claim["status"] == "in_progress"
            and claim["thread_id"] is not None
            and resume(claim, llm, screen)
        )
        if not resumed and claim["decision"] is None:
            thread_id = str(uuid.uuid4())
            with tools.backend() as client:
                client.post(
                    f"/api/claims/{claim_id}/start", json={"thread_id": thread_id}
                ).raise_for_status()
            run(claim_id, thread_id, llm, run_id, screen)
    except PASSES:
        raise
    except Exception as exc:  # noqa: BLE001 - one bad claim must not stop the run
        _stage(claim_id, f"failed: {exc}")
    claim = _load(claim_id)
    if claim["decision"] is not None:
        return report(claim), "done"
    return release(claim)


def work_claim(
    claim_id: str, run_id: str, llm: BaseChatModel | None = None
) -> tuple[str, str]:
    """Work one claim for a run. A rate limit or a timeout is not settled."""
    result = work(claim_id, llm, run_id)
    _clear_held_copy(claim_id)
    return result


def _clear_held_copy(claim_id: str) -> None:
    """A copy held for sign-off is finished, so its saved progress is cleared."""
    claim = _load(claim_id)
    thread_id = claim.get("thread_id")
    held = claim.get("source_claim_id") and claim["status"] == "waiting_for_sign_off"
    if held and thread_id:
        checkpointer().delete_thread(thread_id)


def release(claim: dict[str, Any]) -> tuple[str, str]:
    """Send a claim with no decision back to the queue, or leave it for a handler."""
    claim_id = claim["claim_id"]
    result = "handler" if claim["failures"] >= 1 else "retry"
    with tools.backend() as client:
        client.post(
            f"/api/claims/{claim_id}/release", json={"result": result}
        ).raise_for_status()
    _activity(claim_id, "Stopped before recording a decision.")
    if result == "handler":
        return f"{claim_id} failed twice and is left for a handler.", "left_for_handler"
    return f"{claim_id} failed and is back in the queue.", "todo"


def carry_on(llm: BaseChatModel | None = None) -> list[str]:
    """Carry on each claim that was stopped or signed off while the agent was away."""
    with tools.backend() as client:
        listed = client.get("/api/claims").json()
    lines = []
    for row in listed:
        if row["status"] != "in_progress":
            continue
        claim = _load(row["claim_id"])
        if claim["thread_id"] is not None:
            lines.append(work(claim["claim_id"], llm)[0])
    return lines
