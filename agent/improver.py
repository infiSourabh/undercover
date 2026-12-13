"""The improver. Its tools use improver_api, not the claim agent's client."""

from __future__ import annotations

import os
from typing import Any, cast

from langchain.agents import create_agent
from langchain.agents.middleware import (
    HumanInTheLoopMiddleware,
    ModelCallLimitMiddleware,
)
from langchain.agents.middleware.human_in_the_loop import InterruptOnConfig
from langchain.agents.middleware.types import AgentMiddleware
from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langfuse.langchain import CallbackHandler
from langgraph.config import get_config
from langgraph.types import Command
from pydantic import SecretStr

from agent import graph, tools
from agent.improver_api import (
    _one,
    allowed,
    configurations,
    record,
    results,
    run_evaluation,
    save_configuration,
    save_recipe,
)
from agent.improver_api import (
    recipe as current_recipe,
)

MAX_MODEL_CALLS = 30
REFUSAL = "{model} at {effort} isn't allowed. Choose from the models allowed."


class _OneAtATime(AgentMiddleware):
    """A reply never holds two proposals."""

    def wrap_model_call(self, request, handler):
        settings = {**request.model_settings, "parallel_tool_calls": False}
        return handler(request.override(model_settings=settings))


def improver_model() -> ChatOpenAI:
    """GPT-6 Luna at medium effort, or MODEL_NAME at the default effort."""
    name = tools.model_name()
    return ChatOpenAI(
        model=name or tools.DEFAULT_MODEL,
        base_url=tools.OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort="default" if name else "medium",
    )


def instructions() -> str:
    """The goal and the rules, with the current recipe under a heading."""
    return (
        "Improve the claim agent's configuration so the held-out scores meet "
        "the objectives. Follow the recipe. A change never names a claim. "
        "The claim agent works from its instructions, the context layer's "
        "definitions, plans, rules, reference data and documents, and its "
        "memory of the customer. It reads the claim, the policy and the "
        "customer's earlier claims, and it looks up terms, fields, plans, "
        "rules, reference data and documents, searches that memory, and works "
        "out a payout.\n\n## Recipe\n" + current_recipe()
    )


def _when(request) -> bool:
    """Interrupt only for a model the handler is allowed to approve."""
    if request.tool_call["name"] != "propose_change":
        return True
    args = request.tool_call["args"]
    return allowed(str(args.get("model", "")), str(args.get("reasoning_effort", "")))


def _thread_id() -> str:
    configurable = get_config().get("configurable") or {}
    return str(configurable.get("thread_id", ""))


@tool
def read_results() -> str:
    """Read the current version, its scores, and the claims it got wrong."""
    return str(results(_thread_id()))


@tool
def propose_change(
    instructions: str, model: str, reasoning_effort: str, reason: str
) -> str:
    """Propose a new version of the claim agent's configuration.

    A human reviews it before it is saved.
    """
    if not allowed(model, reasoning_effort):
        return REFUSAL.format(model=model, effort=reasoning_effort)
    saved = save_configuration(
        {
            "instructions": instructions,
            "model": model,
            "reasoning_effort": reasoning_effort,
            "reason": reason,
            "handler_id": _handler(),
        }
    )
    return f"Saved as version {saved['version']}. Run the evaluation next."


@tool
def propose_recipe(recipe: str, reason: str) -> str:
    """Propose a new version of the recipe. A human reviews it before it is saved."""
    saved = save_recipe({"recipe": recipe, "reason": reason, "handler_id": _handler()})
    return f"Saved recipe version {saved['version']}."


@tool("run_evaluation")
def run_evaluation_tool() -> str:
    """Run the newest version on both sets, then keep it or roll it back."""
    return run_evaluation(_thread_id())


def build(model, saver, prompt: str):
    """The improver for one process. Tests pass an in-memory saver."""
    pause: InterruptOnConfig = {
        "allowed_decisions": ["approve", "reject"],
        "when": _when,
    }
    return create_agent(
        model=model,
        tools=[read_results, propose_change, run_evaluation_tool, propose_recipe],
        system_prompt=prompt,
        middleware=cast(
            Any,
            [
                _OneAtATime(),
                ModelCallLimitMiddleware(run_limit=MAX_MODEL_CALLS),
                HumanInTheLoopMiddleware(
                    interrupt_on={"propose_change": pause, "propose_recipe": pause}
                ),
            ],
        ),
        checkpointer=saver,
    )


def agent():
    """The improver on its own checkpointer."""
    return build(improver_model(), graph.checkpointer(), instructions())


def opening(round_id: str) -> None:
    """Run the current version's missing whole-set evaluations, in this process."""
    report = results(round_id)
    version = int(report["version"])
    model = _current_model()
    pending: list[str] = []
    if int(report["queue_runs"]) < 1:
        pending.append("queue")
    pending.extend(["held_out"] * max(0, 2 - int(report["held_out_runs"])))
    for index, set_name in enumerate(pending, start=1):
        record(
            round_id,
            _stage(
                f"First evaluations, {index} of {len(pending)}", index, len(pending)
            ),
        )
        _one(round_id, version, set_name, model)


def drive(round_id: str, handler_id: str, decision: dict[str, str] | None) -> None:
    """Run until a proposal is waiting or the round is finished."""
    compiled = agent()
    config = cast(
        RunnableConfig,
        {
            "configurable": {"thread_id": round_id},
            "durability": "sync",
        },
    )
    if os.getenv("LANGFUSE_PUBLIC_KEY"):
        config["callbacks"] = [CallbackHandler()]
        config["metadata"] = {"langfuse_session_id": round_id}
    if decision is None:
        record(round_id, _stage("The improver is working", 0, 0))
        result = compiled.invoke(
            {"messages": [{"role": "user", "content": "Start the round."}]},
            config,
        )
    else:
        result = compiled.invoke(
            Command(resume={"decisions": [decision]}),
            config,
        )
    interrupt = result.get("__interrupt__")
    if interrupt:
        _record_waiting(round_id, interrupt)
        return
    record(round_id, _stage("Finished", 0, 0))


def _record_waiting(round_id: str, interrupt: Any) -> None:
    request = interrupt[0].value["action_requests"][0]
    args = request["args"]
    stage = (
        "A recipe is waiting for approval"
        if request["name"] == "propose_recipe"
        else "A change is waiting for approval"
    )
    record(
        round_id,
        {
            "stage": stage,
            "done": 0,
            "of": 0,
            "tool": request["name"],
            "instructions": str(args.get("instructions", "")),
            "model": str(args.get("model", "")),
            "reasoning_effort": str(args.get("reasoning_effort", "")),
            "recipe": str(args.get("recipe", "")),
            "reason": str(args.get("reason", "")),
        },
    )


def _stage(stage: str, done: int, total: int) -> dict[str, Any]:
    return {
        "stage": stage,
        "done": done,
        "of": total,
        "tool": "",
        "instructions": "",
        "model": "",
        "reasoning_effort": "",
        "recipe": "",
        "reason": "",
    }


def _current_model() -> str:
    listed = configurations()
    current = int(listed["current"])
    for row in listed["versions"]:
        if int(row["version"]) == current:
            return str(row["model"])
    return tools.DEFAULT_MODEL


def _handler() -> str:
    return "HND-01"


def rejection_text(reason: str) -> str:
    """The sentence a rejected proposal puts in front of the model."""
    return f"User rejected the tool call for `propose_change` with reason: {reason}"


def seen_reason(messages: list[Any], reason: str) -> bool:
    """Whether a stub model's next messages include the handler's reason."""
    for message in messages:
        if isinstance(message, ToolMessage) and reason in str(message.content):
            return True
        if reason in str(message):
            return True
    return False
