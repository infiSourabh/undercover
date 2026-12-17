"""The Copilot as a hand-written LangGraph StateGraph."""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Annotated, Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from agent import copilot_api, copilot_tools, memory, routing, tools
from agent.graph import RETRY, checkpointer

logger = logging.getLogger(__name__)
MAX_MODEL_CALLS = 25
STOP_MESSAGE = "I need to stop there."
AUTH_FAILED = "I could not confirm who is signed in."
PREFERENCES = "preferences"
FACTS = "facts"


class CopilotContext(TypedDict):
    """Run-scoped values. The handler's sign-in lives here, not on state."""

    token: str


class CopilotState(TypedDict):
    """What the graph keeps for one conversation turn."""

    messages: Annotated[list, add_messages]
    conversation_id: str
    turn_id: str
    message: str
    handler_id: str
    instructions: str
    model_calls: int
    cost: float
    seconds: float
    answer: str
    failed: bool
    pause: dict[str, Any]


def _token(runtime: Runtime[CopilotContext]) -> str:
    ctx = runtime.context
    if isinstance(ctx, dict):
        return str(ctx["token"])
    return str(ctx.token)


def _usage(state: CopilotState, message: Any) -> float:
    usage = (getattr(message, "response_metadata", None) or {}).get("token_usage") or {}
    return float(state.get("cost") or 0) + float(usage.get("cost") or 0)


def _elapsed(started: float, state: CopilotState) -> float:
    return float(state.get("seconds") or 0) + (time.perf_counter() - started)


def _memory_store(store: Any) -> Any:
    if store is not None:
        return store
    memory_id = os.getenv("UNDERCOVER_COPILOT_MEMORY_ID", "")
    if not memory_id:
        return None
    return memory.open_store(memory_id)


def _namespace(handler_id: str, kind: str) -> tuple[str, str, str]:
    return ("handlers", handler_id, kind)


def _search_memory(store: Any, handler_id: str, query: str) -> list[str]:
    found: list[str] = []
    for kind in (PREFERENCES, FACTS):
        for item in store.search(_namespace(handler_id, kind), query=query):
            text = memory._text(item)
            if text:
                found.append(text)
    return found


def _pause_payload(content: Any) -> dict[str, Any] | None:
    if not isinstance(content, str) or "pause" not in content:
        return None
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return None
    if isinstance(payload, dict) and payload.get("pause"):
        return payload
    return None


def after_agent(state: CopilotState):
    """Run tools while the model asks, otherwise remember the answer."""
    if state.get("failed"):
        return "finish"
    last = state["messages"][-1]
    if getattr(last, "tool_calls", None):
        return "tools"
    return "remember"


def after_tools(state: CopilotState):
    """Pause for a sign-off when request_sign_off succeeded."""
    last = state["messages"][-1]
    payload = _pause_payload(getattr(last, "content", ""))
    if payload:
        return "confirm"
    return "agent"


def after_identify(state: CopilotState):
    """Fail the turn when the sign-in was rejected."""
    return "finish" if state.get("failed") else "recall"


def after_confirm(state: CopilotState):
    """Fail the turn when a resumed sign-in is rejected."""
    return "finish" if state.get("failed") else "agent"


class _Loop:
    """The Copilot nodes, sharing the bound model and the memory store."""

    def __init__(self, llm: BaseChatModel, mem: Any, chosen: list) -> None:
        self.model = llm.bind_tools(chosen)
        self.mem = mem

    def identify(self, state: CopilotState, runtime: Runtime[CopilotContext]):
        started = time.perf_counter()
        try:
            me = copilot_api.get_me(_token(runtime))
            prompt = copilot_api.instructions(_token(runtime))
        except copilot_api.CopilotAuthError:
            return {
                "failed": True,
                "answer": AUTH_FAILED,
                "seconds": _elapsed(started, state),
            }
        return {
            "handler_id": me["handler_id"],
            "instructions": prompt,
            "failed": False,
            "seconds": _elapsed(started, state),
        }

    def recall(self, state: CopilotState, runtime: Runtime[CopilotContext]):
        started = time.perf_counter()
        if self.mem is None:
            return {"seconds": _elapsed(started, state)}
        token = _token(runtime)
        conversation_id = state["conversation_id"]
        step_id = copilot_api.start_step(
            conversation_id,
            token,
            {
                "turn_id": state["turn_id"],
                "name": "recall",
                "category": "memory",
                "input": state["message"],
            },
        )
        try:
            found = _search_memory(self.mem, state["handler_id"], state["message"])
            copilot_api.finish_step(
                conversation_id, token, step_id, "done", json.dumps(found)[:4000]
            )
        except Exception:  # noqa: BLE001 - a store error must not fail the turn
            logger.warning("Copilot recall failed", exc_info=True)
            copilot_api.finish_step(
                conversation_id,
                token,
                step_id,
                "failed",
                "Memory could not be searched.",
            )
        return {"seconds": _elapsed(started, state)}

    def agent(self, state: CopilotState):
        started = time.perf_counter()
        if state["model_calls"] >= MAX_MODEL_CALLS:
            reply = AIMessage(content=STOP_MESSAGE)
            return {
                "messages": [reply],
                "answer": STOP_MESSAGE,
                "seconds": _elapsed(started, state),
            }
        system = SystemMessage(state["instructions"])
        reply = self.model.invoke([system, *state["messages"]])
        calls = state["model_calls"] + 1
        text = str(getattr(reply, "content", "") or "")
        if calls >= MAX_MODEL_CALLS and getattr(reply, "tool_calls", None):
            reply = AIMessage(content=STOP_MESSAGE)
            text = STOP_MESSAGE
        return {
            "messages": [reply],
            "model_calls": calls,
            "cost": _usage(state, reply),
            "answer": text,
            "seconds": _elapsed(started, state),
        }

    def confirm(self, state: CopilotState, runtime: Runtime[CopilotContext]):
        started = time.perf_counter()
        token = _token(runtime)
        try:
            copilot_api.get_me(token)
        except copilot_api.CopilotAuthError:
            return {
                "failed": True,
                "answer": AUTH_FAILED,
                "seconds": _elapsed(started, state),
            }
        last = state["messages"][-1]
        payload = _pause_payload(getattr(last, "content", "")) or {}
        payload = payload or state.get("pause") or {}
        answer = interrupt(
            {
                "claim_id": payload.get("claim_id"),
                "tool_call_id": payload.get("tool_call_id"),
            }
        )
        tool_call_id = str(payload.get("tool_call_id") or "")
        if answer.get("accepted"):
            path = f"/api/claims/{payload['claim_id']}/sign-off"
            copilot_api.post(path, token, {})
            result = "Signed off and paid."
        else:
            result = "Cancelled. The claim was not signed off."
        tool_message = ToolMessage(
            content=result, tool_call_id=tool_call_id, name="request_sign_off"
        )
        return {
            "messages": [tool_message],
            "pause": {},
            "seconds": _elapsed(started, state),
        }

    def remember(self, state: CopilotState):
        started = time.perf_counter()
        if self.mem is None or state.get("failed"):
            return {"seconds": _elapsed(started, state)}
        try:
            handler_id = state["handler_id"]
            self.mem.put(
                _namespace(handler_id, PREFERENCES),
                f"{state['conversation_id']}-handler",
                {"message": HumanMessage(state["message"])},
            )
            self.mem.put(
                _namespace(handler_id, FACTS),
                f"{state['conversation_id']}-answer",
                {"message": AIMessage(state.get("answer") or "")},
            )
        except Exception:  # noqa: BLE001 - the answer stands if memory is down
            logger.warning("Copilot remember failed", exc_info=True)
        return {"seconds": _elapsed(started, state)}

    def finish(self, state: CopilotState, runtime: Runtime[CopilotContext]):
        token = _token(runtime)
        status = "failed" if state.get("failed") else "done"
        answer = state.get("answer") or (AUTH_FAILED if status == "failed" else "")
        copilot_api.record_turn(
            state["conversation_id"],
            token,
            {
                "turn_id": state["turn_id"],
                "status": status,
                "answer": answer,
                "model_calls": int(state.get("model_calls") or 0),
                "cost": float(state.get("cost") or 0),
                "seconds": float(state.get("seconds") or 0),
            },
        )
        return {}


def build_graph(
    llm: BaseChatModel,
    saver: BaseCheckpointSaver,
    store: Any = None,
    poll_interval: float = 3.0,
    time_limit: float = 900.0,
):
    """Build the Copilot graph. create_agent is not used."""
    mem = _memory_store(store)
    chosen = copilot_tools.copilot_tools(
        poll_interval, time_limit, with_memory=mem is not None
    )
    loop = _Loop(llm, mem, chosen)
    builder = StateGraph(CopilotState, context_schema=CopilotContext)
    builder.add_node("identify", loop.identify, retry_policy=RETRY)
    builder.add_node("recall", loop.recall, retry_policy=RETRY)
    builder.add_node("agent", loop.agent, retry_policy=RETRY)
    builder.add_node("tools", ToolNode(chosen), retry_policy=RETRY)
    builder.add_node("confirm", loop.confirm)
    builder.add_node("remember", loop.remember)
    builder.add_node("finish", loop.finish, retry_policy=RETRY)
    builder.add_edge(START, "identify")
    builder.add_conditional_edges("identify", after_identify, ["recall", "finish"])
    builder.add_edge("recall", "agent")
    builder.add_conditional_edges("agent", after_agent, ["tools", "remember", "finish"])
    builder.add_conditional_edges("tools", after_tools, ["confirm", "agent"])
    builder.add_conditional_edges("confirm", after_confirm, ["agent", "finish"])
    builder.add_edge("remember", "finish")
    builder.add_edge("finish", END)
    return builder.compile(checkpointer=saver, store=mem)


def _config(conversation_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": conversation_id}}


def _start_state(conversation_id: str, turn_id: str, message: str) -> CopilotState:
    return {
        "messages": [HumanMessage(message)],
        "conversation_id": conversation_id,
        "turn_id": turn_id,
        "message": message,
        "handler_id": "",
        "instructions": "",
        "model_calls": 0,
        "cost": 0.0,
        "seconds": 0.0,
        "answer": "",
        "failed": False,
        "pause": {},
    }


def _invoke(compiled, payload, conversation_id: str, token: str) -> None:
    route_token = routing.set_route(routing.bound(compiled))
    try:
        compiled.invoke(
            payload,
            _config(conversation_id),
            context={"token": token},
            durability="sync",
        )
    finally:
        routing.reset_route(route_token)


def _compile(options: dict[str, Any] | None):
    opts = options or {}
    return copilot_graph(
        opts.get("llm"),
        opts.get("saver"),
        opts.get("store"),
        poll_interval=float(opts.get("poll_interval", 3.0)),
        time_limit=float(opts.get("time_limit", 900.0)),
    )


def run(
    conversation_id: str,
    turn_id: str,
    message: str,
    token: str,
    options: dict[str, Any] | None = None,
) -> None:
    """Work one Copilot turn. The sign-in is graph context, never checkpointed."""
    compiled = _compile(options)
    try:
        _invoke(
            compiled,
            _start_state(conversation_id, turn_id, message),
            conversation_id,
            token,
        )
    except GraphInterrupt:
        return
    except Exception:  # noqa: BLE001 - a graph error marks the turn failed
        try:
            copilot_api.record_turn(
                conversation_id,
                token,
                {
                    "turn_id": turn_id,
                    "status": "failed",
                    "answer": "Something went wrong.",
                    "model_calls": 0,
                    "cost": 0,
                    "seconds": 0,
                },
            )
        except copilot_api.CopilotApiError:
            logger.warning("Could not mark the Copilot turn failed", exc_info=True)
        raise


def resume(
    conversation_id: str,
    turn_id: str,
    accepted: bool,
    token: str,
    options: dict[str, Any] | None = None,
) -> None:
    """Resume a paused confirmation with the handler's answer."""
    compiled = _compile(options)
    _invoke(
        compiled,
        Command(resume={"accepted": accepted}),
        conversation_id,
        token,
    )


def copilot_graph(
    llm: BaseChatModel | None = None,
    saver: BaseCheckpointSaver | None = None,
    store: Any = None,
    poll_interval: float = 3.0,
    time_limit: float = 900.0,
):
    """Compile the Copilot graph with its checkpointer and tools."""
    route = routing.choose_route()
    compiled = build_graph(
        llm or tools.model(),
        saver or checkpointer(),
        store,
        poll_interval,
        time_limit,
    )
    routing.bind(compiled, route)  # pyright: ignore[reportArgumentType]
    return compiled
