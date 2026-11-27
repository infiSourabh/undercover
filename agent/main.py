"""The UnderCover Agent: the queue agent and the command line."""

from __future__ import annotations

import contextvars
import json
import sys
from typing import Any

import httpx
from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ModelRetryMiddleware,
    ToolRetryMiddleware,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from agent import graph, tools

_current: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "queue_run", default=None
)
MAX_FAILURES = 2


def queue_middleware():
    """Return the middleware for a queue run."""
    return [
        ModelRetryMiddleware(),
        ToolRetryMiddleware(),
        ModelCallLimitMiddleware(run_limit=40, exit_behavior="end"),
    ]


def _state() -> dict:
    state = _current.get()
    if state is None:
        raise RuntimeError("No queue run is in progress.")
    return state


def _set_todo(client: httpx.Client, claim_id: str, status: str) -> None:
    run_id = str(_state()["run_id"])
    items = list(client.get("/api/runs/current").json()["items"])
    found = False
    for item in items:
        if item["claim_id"] == claim_id:
            item["status"] = status
            found = True
    if not found:
        items.append({"claim_id": claim_id, "status": status})
    client.put(f"/api/runs/{run_id}/todos", json={"items": items}).raise_for_status()


def work_claim(claim_id: str) -> str:
    """Hand one claim to a claim agent. It answers in one line."""
    state = _state()
    taken: set[str] = state["taken"]
    with tools.backend() as client:
        claim = client.get(f"/api/claims/{claim_id}").json()
        if claim["decision"] is not None and claim["status"] != "in_progress":
            _set_todo(client, claim_id, "done")
            return graph.report(claim)
        if int(claim["failures"]) >= MAX_FAILURES:
            _set_todo(client, claim_id, "left_for_handler")
            return f"{claim_id} failed twice and is left for a handler."
        if claim_id not in taken and len(taken) >= int(state["max_claims"]):
            cap = state["max_claims"]
            return f"The cap for this run is {cap}. Leave {claim_id} waiting."
        taken.add(claim_id)
        _set_todo(client, claim_id, "in_progress")
    line, todo = graph.work(claim_id, state["llm"])
    with tools.backend() as client:
        _set_todo(client, claim_id, todo)
    return line


@tool
def list_waiting() -> str:
    """List the claims still waiting, in claim id order."""
    with tools.backend() as client:
        claims = client.get("/api/claims").json()
    waiting = [
        {"claim_id": claim["claim_id"], "summary": claim["summary"]}
        for claim in claims
        if claim["status"] == "waiting"
    ]
    return json.dumps(waiting)


@tool
def update_todos(items: list[dict]) -> str:
    """Replace the to-do list. Each item has claim_id and status."""
    state = _state()
    with tools.backend() as client:
        response = client.put(
            f"/api/runs/{state['run_id']}/todos", json={"items": items}
        )
    if response.status_code == httpx.codes.CONFLICT:
        return str(response.json()["detail"])
    response.raise_for_status()
    return f"To-do list has {len(items)} items."


@tool("work_claim")
def work_claim_tool(claim_id: str) -> str:
    """Hand one claim to a fresh claim helper. It answers in one line."""
    return work_claim(claim_id)


@tool
def finish(summary: str) -> str:
    """Store the short summary for the handlers."""
    state = _state()
    with tools.backend() as client:
        client.post(
            f"/api/runs/{state['run_id']}/summary", json={"summary": summary}
        ).raise_for_status()
    return summary


QUEUE_TOOLS = [list_waiting, update_todos, work_claim_tool, finish]


def catch_up() -> None:
    """Work a waiting claim the run still has room for."""
    state = _state()
    taken: set[str] = state["taken"]
    while True:
        with tools.backend() as client:
            claims = client.get("/api/claims").json()
        waiting = [c["claim_id"] for c in claims if c["status"] == "waiting"]
        retry = [claim_id for claim_id in waiting if claim_id in taken]
        if retry:
            work_claim(retry[0])
            continue
        if len(taken) >= int(state["max_claims"]):
            return
        fresh = [claim_id for claim_id in waiting if claim_id not in taken]
        if not fresh:
            return
        work_claim(fresh[0])


def _unfinished_run(client: httpx.Client) -> dict | None:
    response = client.get("/api/runs/current")
    if response.status_code == httpx.codes.NOT_FOUND:
        return None
    current = response.json()
    return current if current["summary"] is None else None


def run_queue(max_claims: int, llm: BaseChatModel | None = None) -> str:
    """Finish a stopped queue run, or start one capped at max_claims."""
    with tools.backend() as client:
        current = _unfinished_run(client)
        if current is None:
            current = client.post("/api/runs", json={"max_claims": max_claims}).json()
        else:
            print(f"Finishing the queue run that was stopped, {current['run_id']}.")
        cap = int(current["max_claims"])
        prompt = client.get("/api/instructions").json()["queue"].format(cap=cap)
    taken = {item["claim_id"] for item in current["items"]}
    token = _current.set(
        {"run_id": current["run_id"], "max_claims": cap, "llm": llm, "taken": taken}
    )
    try:
        agent = create_agent(
            llm or tools.model(),
            tools=QUEUE_TOOLS,
            system_prompt=prompt,
            middleware=queue_middleware(),
            checkpointer=graph.checkpointer(),
        )
        config: RunnableConfig = {
            "configurable": {"thread_id": f"run-{current['run_id']}"}
        }
        start: Any = {
            "messages": [
                {"role": "user", "content": f"Work up to {cap} waiting claims."}
            ]
        }
        try:
            resuming = bool(agent.get_state(config).next)
            result = agent.invoke(
                None if resuming else start, config, durability="sync"
            )
            reply = result["messages"][-1].text
        except Exception as exc:  # noqa: BLE001 - the run still checks and summarizes
            reply = f"The run stopped: {exc}"
        catch_up()
        with tools.backend() as client:
            if _unfinished_run(client) is not None:
                client.post(
                    f"/api/runs/{current['run_id']}/summary", json={"summary": reply}
                )
        return reply
    finally:
        _current.reset(token)


def cli() -> None:
    """Carry on stopped claims, then run the queue, capped, or one named claim."""
    for line in graph.carry_on():
        print(line)
    args = sys.argv[1:]
    if len(args) == 1 and not args[0].isdigit():
        print(graph.work(args[0])[0])
        return
    if len(args) == 1:
        run_queue(int(args[0]))
        return
    with tools.backend() as client:
        claims = client.get("/api/claims").json()
    run_queue(sum(claim["status"] == "waiting" for claim in claims))
