"""The UnderCover backend."""

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from mangum import Mangum
from pydantic import BaseModel, Field
from sqlalchemy import Engine, select

from backend import copilot_service
from backend.actions import (
    StoreError,
    has_decision,
    hold_for_gateway,
    list_activity,
    pay,
    record_activity,
    report_progress,
    save_calculation,
    send_back,
    set_status,
    sign_off,
    start_claim,
    take_claim,
    usd,
)
from backend.actions import decide as store_decide
from backend.agent_service import ask_agent, notify_agent, request_run
from backend.auth import (
    guard_request,
    jwks_client,
    require_copilot_handler,
    require_handler,
    require_senior,
    supabase_url,
)
from backend.copilot import (
    add_message,
    answer_confirmation,
    copilot_instructions,
    create_conversation,
    finish_step,
    get_conversation,
    list_conversations,
    pause_turn,
    record_turn,
    start_step,
)
from backend.db import database_url, is_seeded, make_engine, recipes, seed
from backend.db import settings as settings_table
from backend.judge import origin as openrouter_origin
from backend.payout import Benefit, Line, work_out_payout
from backend.rounds import (
    add_cost,
    afford,
    create_round,
    get_round,
    link_run,
    list_rounds,
    read_results,
    record_decision,
    record_round,
    record_verdict,
    save_configuration,
    save_recipe,
    stop_open_rounds,
    stop_round,
)
from backend.rounds import (
    start_claim as allow_claim,
)
from backend.runs import (
    add_run_claims,
    create_run,
    current_dispatch,
    finish_run,
    get_evaluation,
    list_evaluations,
    list_run_claims,
    list_run_measures,
    release_claim,
    stop_running,
)
from backend.runs import (
    get_run as load_run,
)
from backend.settings import copilot_model, read_settings, save_settings
from backend.store import (
    NAME_LIMIT,
    approval_limit,
    claim_history,
    get_customer,
    get_policy,
    get_policy_wording,
    instructions,
    list_claims,
    list_handlers,
    list_section_headings,
    over_limit_sign_offs,
    search_customers,
)
from backend.store import get_claim as load_claim
from backend.store import get_document as load_document
from backend.usage import record_time, record_usage
from backend.versions import get_configuration, list_configurations

router = APIRouter()
_NOTE_LIMIT = 1000

AGENT_OPERATIONS = (
    "get_claim",
    "get_policy",
    "get_claim_history",
    "calculate_payout",
    "record_decision",
    "pay_claim",
)


class DecisionBody(BaseModel):
    outcome: str
    payout: float
    explanation: str
    policy_section: str
    decided_by: str = ""


class PaymentBody(BaseModel):
    amount: float


class NoteBody(BaseModel):
    note: str


class ProgressBody(BaseModel):
    kind: Literal["claim"]
    subject_id: str


class ActivityBody(BaseModel):
    message: str
    status: str | None = None
    kind: str | None = None
    detail: dict[str, Any] | None = None


class RunBody(BaseModel):
    thread_id: str


class StartBody(BaseModel):
    thread_id: str


class CreateRunBody(BaseModel):
    kind: Literal["dispatch", "evaluation"]
    n: int = Field(ge=1, le=25)
    set_name: Literal["", "queue", "held_out"]
    scope: Literal["", "all", "tiny"]
    model: str
    reasoning: Literal["none", "low", "medium", "minimal", "default"]


class RunClaimsBody(BaseModel):
    claim_ids: list[str]


class DispatchBody(BaseModel):
    n: int = Field(ge=1, le=25)


class EvaluationBody(BaseModel):
    n: int = Field(ge=1, le=25)
    set_name: Literal["queue", "held_out"]
    scope: Literal["all", "tiny"]


class SettingsBody(BaseModel):
    approval_limit: float
    accuracy_floor: float
    grade_floor: float
    noise_accuracy: float
    noise_grade: float
    noise_cost: float
    noise_time: float
    tolerance_accuracy: float
    tolerance_grade: float
    tolerance_cost: float
    tolerance_time: float
    spending_limit: float
    agents_at_once: int = Field(ge=1, le=25)


class StopBody(BaseModel):
    status: Literal["stopped"]


class FinishBody(BaseModel):
    status: Literal["finished", "stopped"]


class ReleaseBody(BaseModel):
    result: str


class UsageBody(BaseModel):
    run_id: str
    prompt_tokens: int
    completion_tokens: int
    cost: float


class TimeBody(BaseModel):
    run_id: str
    seconds: float


class PayoutBody(BaseModel):
    policy_id: str
    benefit: Benefit
    lines: list[Line]
    paid_by_others: float
    claim_id: str = ""


class StartClaimBody(BaseModel):
    claim_id: str


class RoundCreateBody(BaseModel):
    thread_id: str


class RoundRecordBody(BaseModel):
    stage: str
    done: int
    of: int
    tool: str
    instructions: str
    model: str
    reasoning_effort: str
    recipe: str
    reason: str


class RoundDecisionBody(BaseModel):
    handler_id: str
    decision: str
    reason: str


class ConfigurationBody(BaseModel):
    instructions: str
    model: str
    reasoning_effort: str
    reason: str
    handler_id: str


class RecipeBody(BaseModel):
    recipe: str
    reason: str
    handler_id: str


class RoundUsageBody(BaseModel):
    cost: float


class VerdictBody(BaseModel):
    version: int
    kept: bool
    why: str
    accuracy: float
    grade: float
    cost_per_claim: float
    seconds_per_claim: float
    before_accuracy: float
    before_grade: float
    before_cost_per_claim: float
    before_seconds_per_claim: float
    grade_missing: bool


class RoundRunBody(BaseModel):
    version: int
    set_name: Literal["queue", "held_out"]
    scope: Literal["all", "tiny"]
    model: str
    reasoning: Literal["none", "low", "medium", "minimal", "default"]
    n: int = Field(ge=1, le=25)


class RejectBody(BaseModel):
    reason: str


class SearchCustomersBody(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_LIMIT)


class CopilotMessageBody(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ConfirmationBody(BaseModel):
    accepted: bool


class StartStepBody(BaseModel):
    turn_id: str
    name: str
    category: Literal["claims", "records", "context", "agent", "memory", "action"]
    input: str


class FinishStepBody(BaseModel):
    state: Literal["done", "refused", "failed"]
    result: str


class RecordTurnBody(BaseModel):
    turn_id: str
    status: Literal["done", "failed", "stopped"]
    answer: str
    model_calls: int
    cost: float
    seconds: float


class PauseTurnBody(BaseModel):
    turn_id: str
    claim_id: str
    customer_name: str
    amount: float
    reason: str


def _db(request: Request) -> Engine:
    return request.app.state.engine


def _call(fn, *args):
    try:
        return fn(*args)
    except StoreError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("/api/agent/openapi.json", operation_id="agent_openapi")
def agent_openapi(request: Request) -> dict[str, Any]:
    """The claim agent's operations, for the Gateway."""
    spec = request.app.openapi()
    paths: dict[str, Any] = {}
    for path, item in spec["paths"].items():
        kept = {
            method: operation
            for method, operation in item.items()
            if isinstance(operation, dict)
            and operation.get("operationId") in AGENT_OPERATIONS
        }
        if kept:
            paths[path] = kept
    document = {"openapi": spec["openapi"], "info": spec["info"], "paths": paths}
    if "components" in spec:
        document["components"] = spec["components"]
    return document


@router.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@router.get("/api/claims", operation_id="list_claims")
def get_claims(request: Request) -> list[dict[str, Any]]:
    """Return the claims queue."""
    return list_claims(_db(request))


@router.get("/api/claims/{claim_id}", operation_id="get_claim")
def get_one_claim(claim_id: str, request: Request) -> dict[str, Any]:
    """Return one claim in full."""
    claim = load_claim(_db(request), claim_id)
    if claim is None:
        raise HTTPException(status_code=404, detail=f"Claim {claim_id} not found.")
    return claim


@router.get("/api/claims/{claim_id}/activity", operation_id="list_activity")
def get_activity(claim_id: str, request: Request) -> list[dict[str, Any]]:
    """Return the activity on a claim, oldest first."""
    return _call(list_activity, _db(request), claim_id)


@router.post("/api/claims/{claim_id}/activity", operation_id="record_activity")
def post_activity(
    claim_id: str, body: ActivityBody, request: Request
) -> list[dict[str, Any]]:
    """Append an activity line on a claim."""
    path = _db(request)
    if body.status == "in_progress":
        _call(set_status, path, claim_id, "in_progress")
    elif body.status == "waiting" and not has_decision(path, claim_id):
        _call(set_status, path, claim_id, "waiting")
    return _call(record_activity, path, claim_id, body.message, body.kind, body.detail)


def _section_14(body: DecisionBody) -> None:
    """Refuse an incomplete decision before the claim is read."""
    if not body.explanation.strip():
        raise HTTPException(status_code=422, detail="Section 14 needs a reason.")
    if not body.policy_section.strip():
        raise HTTPException(status_code=422, detail="Section 14 needs a section.")
    if not body.decided_by.strip():
        raise HTTPException(
            status_code=422, detail="Section 14 needs who made the decision."
        )
    if body.outcome == "approve" and round(body.payout, 2) == 0:
        raise HTTPException(
            status_code=422, detail="Section 14: an approval pays something."
        )
    if body.outcome in {"decline", "refer"} and round(body.payout, 2) != 0:
        raise HTTPException(
            status_code=422,
            detail="Section 14: a decline or a referral pays nothing.",
        )


@router.post("/api/claims/{claim_id}/decision", operation_id="record_decision")
def record_claim_decision(
    claim_id: str, body: DecisionBody, request: Request
) -> dict[str, Any]:
    """Record the agent's decision on a claim."""
    _section_14(body)
    return _call(store_decide, _db(request), claim_id, body.model_dump())


@router.get("/api/claims/{claim_id}/history", operation_id="get_claim_history")
def get_claim_history(claim_id: str, request: Request) -> list[dict[str, Any]]:
    """Return the customer's earlier claims."""
    history = claim_history(_db(request), claim_id)
    if history is None:
        raise HTTPException(status_code=404, detail=f"Claim {claim_id} not found.")
    return history


@router.get("/api/policies/{policy_id}", operation_id="get_policy")
def read_policy(policy_id: str, request: Request) -> dict[str, Any]:
    """Return one policy with its plan, limits and add-ons."""
    policy = get_policy(_db(request), policy_id)
    if policy is None:
        raise HTTPException(status_code=404, detail=f"Policy {policy_id} not found.")
    return policy


@router.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(claim_id: str, request: Request) -> dict[str, Any]:
    """Record the signed-in handler's sign-off and pay the approved payout."""
    handler = require_senior(request)
    claim = _call(sign_off, _db(request), claim_id, handler["handler_id"])
    notify_agent(claim_id)
    return claim


@router.post("/api/claims/{claim_id}/send-back", operation_id="send_back_claim")
def send_back_claim(claim_id: str, body: NoteBody, request: Request) -> dict[str, Any]:
    """Send the decision back. The claim stays sent back if the agent is down."""
    note = body.note.strip()
    if not note:
        raise HTTPException(status_code=422, detail="The note is required.")
    if len(note) > _NOTE_LIMIT:
        raise HTTPException(
            status_code=422, detail="The note is at most 1,000 characters."
        )
    handler = require_senior(request)
    claim = _call(send_back, _db(request), claim_id, handler["handler_id"], note)
    notify_agent(claim_id)
    return claim


@router.post("/api/claims/{claim_id}/take", operation_id="take_claim")
def post_take(claim_id: str, request: Request) -> dict[str, Any]:
    """Take a sent-back claim. The second caller is refused."""
    return _call(take_claim, _db(request), claim_id)


@router.post("/api/progress", operation_id="report_progress")
def post_progress(body: ProgressBody, request: Request) -> dict[str, str]:
    """Record that work on a claim is still in hand."""
    _call(report_progress, _db(request), body.kind, body.subject_id)
    return {"kind": body.kind, "subject_id": body.subject_id}


@router.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, body: PaymentBody, request: Request) -> dict[str, Any]:
    """Pay an approved claim when the payout rule allows it."""
    limit = approval_limit(_db(request))
    if round(body.amount, 2) > limit:
        raise HTTPException(
            status_code=403, detail=f"The approval limit is {usd(limit)}."
        )
    return _call(pay, _db(request), claim_id, body.amount)


@router.post("/api/claims/{claim_id}/gateway-hold", operation_id="hold_for_gateway")
def post_gateway_hold(claim_id: str, request: Request) -> dict[str, Any]:
    """Move an approved, unpaid claim in progress to waiting for sign-off."""
    return _call(hold_for_gateway, _db(request), claim_id)


@router.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def post_start(claim_id: str, body: StartBody, request: Request) -> dict[str, Any]:
    """Start a fresh attempt on a claim with a new thread."""
    return _call(start_claim, _db(request), claim_id, body.thread_id)


@router.post("/api/claims/{claim_id}/run", operation_id="run_claim")
def run_claim(claim_id: str, body: RunBody, request: Request) -> dict[str, str]:
    """Ask the agent's service to work one claim."""
    require_handler(request)
    claim = load_claim(_db(request), claim_id)
    if claim is None:
        raise HTTPException(status_code=404, detail=f"Claim {claim_id} not found.")
    if claim["status"] in {"decided", "waiting_for_sign_off"}:
        raise HTTPException(
            status_code=409, detail="This claim is not waiting to be worked."
        )
    request_run(claim_id)
    return {"status": "in_progress"}


@router.post("/api/dispatches", operation_id="start_dispatch", status_code=202)
def post_dispatch(body: DispatchBody, request: Request) -> dict[str, str]:
    """Ask the agent's service to start a dispatch. The agent creates the run first."""
    require_handler(request)
    outcome = ask_agent("/dispatches", body.model_dump())
    return {"status": "accepted", "run_id": str(outcome.get("run_id", ""))}


@router.post("/api/evaluations", operation_id="start_evaluation", status_code=202)
def post_evaluation(body: EvaluationBody, request: Request) -> dict[str, str]:
    """Ask the agent's service to start an evaluation. The agent creates the run."""
    require_handler(request)
    outcome = ask_agent("/evaluations", body.model_dump())
    return {"status": "accepted", "run_id": str(outcome.get("run_id", ""))}


@router.get("/api/evaluations", operation_id="list_evaluations")
def get_evaluations(request: Request) -> list[dict[str, Any]]:
    """Return evaluations, newest first, with their measures."""
    return list_evaluations(_db(request))


@router.get("/api/evaluations/{run_id}", operation_id="get_evaluation")
def get_one_evaluation(run_id: str, request: Request) -> dict[str, Any]:
    """Return one evaluation, scored from its records."""
    return _call(get_evaluation, _db(request), run_id)


@router.get("/api/dispatches/current", operation_id="get_current_dispatch")
def get_current_dispatch(request: Request) -> dict[str, Any]:
    """Return the latest dispatch, or 404 when there has not been one."""
    return _call(current_dispatch, _db(request))


@router.post("/api/runs", operation_id="create_run")
def post_run(body: CreateRunBody, request: Request) -> dict[str, Any]:
    """Store a dispatch or an evaluation."""
    return create_run(_db(request), body.model_dump())


@router.get("/api/runs/{run_id}/claims", operation_id="list_run_claims")
def get_run_claims(run_id: str, request: Request) -> list[dict[str, str]]:
    """Return the claims a run should work, oldest submitted first."""
    return _call(list_run_claims, _db(request), run_id)


@router.get("/api/runs/{run_id}", operation_id="get_run")
def get_one_run(run_id: str, request: Request) -> dict[str, Any]:
    """Return one run a handler may wait on, without labeled evaluation decisions."""
    require_copilot_handler(request)
    return _call(load_run, _db(request), run_id)


@router.get("/api/run-measures", operation_id="list_run_measures")
def get_run_measures(request: Request) -> list[dict[str, Any]]:
    """Return evaluation runs newest first, measures only."""
    require_copilot_handler(request)
    return list_run_measures(_db(request))


@router.post("/api/runs/stop", operation_id="stop_running")
def post_stop(body: StopBody, request: Request) -> dict[str, str]:
    """Mark every run that is still going as stopped."""
    del body
    return stop_running(_db(request))


@router.post("/api/runs/{run_id}/finish", operation_id="finish_run")
def post_finish(run_id: str, body: FinishBody, request: Request) -> dict[str, Any]:
    """Mark a run finished or stopped."""
    return _call(
        finish_run,
        _db(request),
        run_id,
        body.status,
        request.app.state.openrouter_origin,
    )


@router.post("/api/runs/{run_id}/claims", operation_id="add_run_claims")
def post_run_claims(
    run_id: str, body: RunClaimsBody, request: Request
) -> dict[str, Any]:
    """Store the claims a run took, in order."""
    return _call(add_run_claims, _db(request), run_id, body.claim_ids)


@router.post("/api/claims/{claim_id}/usage", operation_id="record_usage")
def post_usage(claim_id: str, body: UsageBody, request: Request) -> dict[str, Any]:
    """Record the tokens and cost of one model reply."""
    return _call(record_usage, _db(request), claim_id, body.model_dump())


@router.post("/api/claims/{claim_id}/time", operation_id="record_time")
def post_time(claim_id: str, body: TimeBody, request: Request) -> dict[str, Any]:
    """Record the time the agent spent working a claim."""
    return _call(record_time, _db(request), claim_id, body.run_id, body.seconds)


@router.post("/api/claims/{claim_id}/release", operation_id="release_claim")
def post_release(claim_id: str, body: ReleaseBody, request: Request) -> dict[str, Any]:
    """Return an undecided claim to the queue, or leave it for a handler."""
    return _call(release_claim, _db(request), claim_id, body.result)


@router.post("/api/payouts", operation_id="calculate_payout")
def post_payout(body: PayoutBody, request: Request) -> dict[str, Any]:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    path = _db(request)
    policy = get_policy(path, body.policy_id)
    if policy is None:
        raise HTTPException(
            status_code=404, detail=f"Policy {body.policy_id} not found."
        )
    result = dict(
        work_out_payout(
            policy, approval_limit(path), body.benefit, body.lines, body.paid_by_others
        )
    )
    if body.claim_id:
        lines = [line.model_dump() for line in body.lines]
        _call(save_calculation, path, body.claim_id, lines, result)
    return result


@router.get("/api/documents/{name}", operation_id="get_document")
def document(name: str, request: Request) -> dict[str, str]:
    """Return one stored document, without its front matter."""
    found = load_document(_db(request), name)
    if found is None:
        raise HTTPException(status_code=404, detail=f"Document {name} not found.")
    return found


@router.get("/api/documents/{name}/sections", operation_id="list_sections")
def list_sections(name: str, request: Request) -> list[str]:
    """Return the section headings of the wording or the manual."""
    headings = list_section_headings(_db(request), name)
    if headings is None:
        raise HTTPException(status_code=404, detail=f"Document {name} not found.")
    return headings


@router.get("/api/policy-wording", operation_id="get_policy_wording")
def policy_wording(request: Request) -> dict[str, str]:
    """Return the policy wording."""
    return {"wording": get_policy_wording(_db(request))}


@router.get("/api/instructions", operation_id="get_instructions")
def get_instructions() -> dict[str, str]:
    """Return the claim agent's instructions."""
    return instructions()


@router.get("/api/configurations", operation_id="list_configurations")
def get_configurations(request: Request) -> dict[str, Any]:
    """Return every configuration version and which one is current."""
    return list_configurations(_db(request))


@router.get("/api/configurations/{version}", operation_id="get_configuration")
def get_one_configuration(version: int, request: Request) -> dict[str, str]:
    """Return one version's instructions, model and reasoning effort."""
    found = get_configuration(_db(request), version)
    if found is None:
        raise HTTPException(
            status_code=404, detail=f"Configuration {version} not found."
        )
    return found


@router.get("/api/settings", operation_id="get_settings")
def get_settings(request: Request) -> dict[str, Any]:
    """Return the settings and the models allowed."""
    return read_settings(_db(request))


@router.put("/api/settings", operation_id="update_settings")
def put_settings(body: SettingsBody, request: Request) -> dict[str, Any]:
    """Change the settings. Only a senior handler can."""
    handler = require_senior(request)
    return save_settings(_db(request), handler["handler_id"], body.model_dump())


@router.get("/api/handlers", operation_id="list_handlers")
def get_handlers(request: Request) -> list[dict[str, Any]]:
    """Return the claims handlers."""
    return list_handlers(_db(request))


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header.removeprefix("Bearer ").strip()
    return ""


@router.get("/api/me", operation_id="get_me")
def get_me(request: Request) -> dict[str, Any]:
    """Return the signed-in handler and the Copilot's model."""
    handler = require_copilot_handler(request)
    return {**handler, **copilot_model()}


@router.get("/api/copilot/instructions", operation_id="get_copilot_instructions")
def get_copilot_instructions(request: Request) -> dict[str, str]:
    """Return the Copilot's instructions, not the claim-agent configuration."""
    require_copilot_handler(request)
    return {"instructions": copilot_instructions()}


@router.post("/api/customers/search", operation_id="search_customers")
def post_customer_search(
    body: SearchCustomersBody, request: Request
) -> list[dict[str, str]]:
    """Find customers by name."""
    require_copilot_handler(request)
    return search_customers(_db(request), body.name.strip())


@router.get("/api/customers/{customer_id}", operation_id="get_customer")
def get_one_customer(customer_id: str, request: Request) -> dict[str, Any]:
    """Return a customer, their policies, earlier claims and queue claims."""
    require_copilot_handler(request)
    found = get_customer(_db(request), customer_id)
    if found is None:
        raise HTTPException(
            status_code=404, detail=f"Customer {customer_id} not found."
        )
    return found


@router.get("/api/over-limit-sign-offs", operation_id="over_limit_sign_offs")
def get_over_limit_sign_offs(request: Request) -> dict[str, Any]:
    """Return how many over-limit payouts were paid and how many have a sign-off."""
    require_copilot_handler(request)
    return over_limit_sign_offs(_db(request))


@router.get("/api/conversations", operation_id="list_conversations")
def get_conversations(request: Request) -> list[dict[str, Any]]:
    """Return this handler's conversations, newest first."""
    handler = require_copilot_handler(request)
    return list_conversations(_db(request), handler["handler_id"])


@router.post("/api/conversations", operation_id="create_conversation")
def post_conversation(body: CopilotMessageBody, request: Request) -> dict[str, Any]:
    """Start a conversation with the handler's first message."""
    handler = require_copilot_handler(request)
    saved = _call(
        create_conversation, _db(request), handler["handler_id"], body.message
    )
    copilot_service.start_turn(
        saved["conversation_id"],
        saved["turn"]["turn_id"],
        body.message,
        _bearer(request),
    )
    return saved


@router.get("/api/conversations/{conversation_id}", operation_id="get_conversation")
def get_one_conversation(conversation_id: str, request: Request) -> dict[str, Any]:
    """Return one conversation this handler owns."""
    handler = require_copilot_handler(request)
    return _call(get_conversation, _db(request), conversation_id, handler["handler_id"])


@router.post(
    "/api/conversations/{conversation_id}/messages",
    operation_id="post_copilot_message",
)
def post_copilot_message(
    conversation_id: str, body: CopilotMessageBody, request: Request
) -> dict[str, Any]:
    """Add a handler message and open a new turn when the last one has finished."""
    handler = require_copilot_handler(request)
    saved = _call(
        add_message, _db(request), conversation_id, handler["handler_id"], body.message
    )
    copilot_service.start_turn(
        conversation_id,
        saved["turn"]["turn_id"],
        body.message,
        _bearer(request),
    )
    return saved


@router.post(
    "/api/conversations/{conversation_id}/confirmation",
    operation_id="answer_copilot_confirmation",
)
def post_copilot_confirmation(
    conversation_id: str, body: ConfirmationBody, request: Request
) -> dict[str, Any]:
    """Record the handler's answer to a confirmation card, then resume the Copilot."""
    handler = require_copilot_handler(request)
    turn_id = _call(
        answer_confirmation,
        _db(request),
        conversation_id,
        handler["handler_id"],
        body.accepted,
    )
    copilot_service.resume_turn(
        conversation_id, turn_id, body.accepted, _bearer(request)
    )
    return _call(get_conversation, _db(request), conversation_id, handler["handler_id"])


@router.post(
    "/api/conversations/{conversation_id}/steps", operation_id="start_copilot_step"
)
def post_copilot_step(
    conversation_id: str, body: StartStepBody, request: Request
) -> dict[str, str]:
    """Start a working step on the current turn."""
    handler = require_copilot_handler(request)
    return _call(
        start_step,
        _db(request),
        conversation_id,
        handler["handler_id"],
        body.model_dump(),
    )


@router.post(
    "/api/conversations/{conversation_id}/steps/{step_id}",
    operation_id="finish_copilot_step",
)
def post_finish_copilot_step(
    conversation_id: str, step_id: str, body: FinishStepBody, request: Request
) -> dict[str, Any]:
    """Finish a step on the current turn."""
    handler = require_copilot_handler(request)
    return _call(
        finish_step,
        _db(request),
        conversation_id,
        step_id,
        handler["handler_id"],
        body.model_dump(),
    )


@router.post(
    "/api/conversations/{conversation_id}/turn", operation_id="record_copilot_turn"
)
def post_copilot_turn(
    conversation_id: str, body: RecordTurnBody, request: Request
) -> dict[str, Any]:
    """Record that a turn ended, with the answer and usage."""
    handler = require_copilot_handler(request)
    return _call(
        record_turn,
        _db(request),
        conversation_id,
        handler["handler_id"],
        body.model_dump(),
    )


@router.post(
    "/api/conversations/{conversation_id}/pause", operation_id="pause_copilot_turn"
)
def post_copilot_pause(
    conversation_id: str, body: PauseTurnBody, request: Request
) -> dict[str, Any]:
    """Pause a turn for a sign-off confirmation."""
    handler = require_copilot_handler(request)
    return _call(
        pause_turn,
        _db(request),
        conversation_id,
        handler["handler_id"],
        body.model_dump(),
    )


@router.post("/api/rounds", operation_id="start_round", status_code=202)
def post_round(request: Request) -> dict[str, str]:
    """Ask the agent's service to start a round. This writes no round."""
    handler = require_senior(request)
    ask_agent("/rounds", {"handler_id": handler["handler_id"]})
    return {"status": "accepted"}


@router.post("/api/rounds/record", operation_id="create_round")
def post_round_record(body: RoundCreateBody, request: Request) -> dict[str, Any]:
    """Open a round for a new thread."""
    return create_round(_db(request), body.thread_id)


@router.get("/api/rounds", operation_id="list_rounds")
def get_rounds(request: Request) -> dict[str, Any]:
    """Return the rounds, newest first, and the chart."""
    return list_rounds(_db(request))


@router.get("/api/rounds/{round_id}", operation_id="get_round")
def get_one_round(round_id: str, request: Request) -> dict[str, Any]:
    """Return one round, its stage and any proposal waiting."""
    return _call(get_round, _db(request), round_id)


@router.get("/api/rounds/{round_id}/results", operation_id="read_round_results")
def get_round_results(round_id: str, request: Request) -> dict[str, Any]:
    """Return the improver's report. Held-out claims stay out of it."""
    return _call(read_results, _db(request), round_id)


@router.post("/api/rounds/{round_id}/record", operation_id="record_round")
def post_record(
    round_id: str, body: RoundRecordBody, request: Request
) -> dict[str, Any]:
    """Store the stage a round has reached."""
    return _call(record_round, _db(request), round_id, body.model_dump())


@router.post("/api/rounds/stop-open", operation_id="stop_open_rounds")
def post_stop_open_rounds(request: Request) -> dict[str, str]:
    """Mark every open round as stopped."""
    return stop_open_rounds(_db(request))


@router.post("/api/rounds/{round_id}/stop", operation_id="stop_round")
def post_stop_round(round_id: str, request: Request) -> dict[str, Any]:
    """Mark the round stopped, then tell the service."""
    require_senior(request)
    saved = _call(stop_round, _db(request), round_id)
    try:
        ask_agent(f"/rounds/{round_id}/stop", {})
    except HTTPException:
        return saved
    return saved


@router.post("/api/rounds/{round_id}/approve", operation_id="approve_proposal")
def post_approve(round_id: str, request: Request) -> dict[str, str]:
    """Pass an approval to the agent's service. This writes no decision."""
    handler = require_senior(request)
    ask_agent(f"/rounds/{round_id}/approve", {"handler_id": handler["handler_id"]})
    return {"status": "accepted"}


@router.post("/api/rounds/{round_id}/reject", operation_id="reject_proposal")
def post_reject(round_id: str, body: RejectBody, request: Request) -> dict[str, str]:
    """Pass a rejection and the handler's reason to the agent's service."""
    handler = require_senior(request)
    ask_agent(
        f"/rounds/{round_id}/reject",
        {"handler_id": handler["handler_id"], "reason": body.reason},
    )
    return {"status": "accepted"}


@router.post("/api/rounds/{round_id}/decision", operation_id="record_round_decision")
def post_decision(
    round_id: str, body: RoundDecisionBody, request: Request
) -> dict[str, Any]:
    """Store the handler's approval or rejection once the service accepts it."""
    return _call(record_decision, _db(request), round_id, body.model_dump())


@router.post("/api/configurations", operation_id="save_configuration")
def post_configuration(body: ConfigurationBody, request: Request) -> dict[str, Any]:
    """Save a configuration version without making it current."""
    return save_configuration(_db(request), body.model_dump())


@router.post("/api/recipes", operation_id="save_recipe")
def post_recipe(body: RecipeBody, request: Request) -> dict[str, Any]:
    """Save a recipe version and make it the current recipe."""
    return save_recipe(_db(request), body.model_dump())


@router.get("/api/recipes/current", operation_id="get_recipe")
def get_current_recipe(request: Request) -> dict[str, str]:
    """Return the recipe the improver is following."""
    engine = _db(request)
    with engine.connect() as conn:
        version = conn.execute(select(settings_table.c.recipe_version)).scalar_one()
        text = conn.execute(
            select(recipes.c.body).where(recipes.c.version == version)
        ).scalar_one()
    return {"recipe": text}


@router.post("/api/rounds/{round_id}/usage", operation_id="record_round_usage")
def post_round_usage(
    round_id: str, body: RoundUsageBody, request: Request
) -> dict[str, Any]:
    """Add the improver's cost to the round."""
    return _call(add_cost, _db(request), round_id, body.cost)


@router.post("/api/rounds/{round_id}/verdict", operation_id="record_verdict")
def post_verdict(round_id: str, body: VerdictBody, request: Request) -> dict[str, Any]:
    """Keep or roll back a version from the round's own settings."""
    return _call(record_verdict, _db(request), round_id, body.model_dump())


@router.post(
    "/api/rounds/{round_id}/evaluations", operation_id="start_round_evaluation"
)
def post_round_evaluation(
    round_id: str, body: RoundRunBody, request: Request
) -> dict[str, Any]:
    """Start one of a round's evaluations on the version under test."""
    engine = _db(request)
    refusal = afford(engine, round_id, body.model, body.set_name, body.scope)
    if refusal:
        raise HTTPException(status_code=409, detail=refusal)
    saved = create_run(
        engine,
        {
            "kind": "evaluation",
            "n": body.n,
            "set_name": body.set_name,
            "scope": body.scope,
            "model": body.model,
            "reasoning": body.reasoning,
        },
        configuration_version=body.version,
    )
    link_run(
        engine,
        round_id,
        {
            "run_id": saved["run_id"],
            "set_name": body.set_name,
            "scope": body.scope,
            "version": body.version,
        },
    )
    return saved


@router.post("/api/runs/{run_id}/start-claim", operation_id="start_round_claim")
def post_start_claim(
    run_id: str, body: StartClaimBody, request: Request
) -> dict[str, str]:
    """Let the next claim start, or stop the evaluation at the spending limit."""
    return _call(allow_claim, _db(request), run_id, body.claim_id)


def _dashboard_dir() -> Path:
    override = os.getenv("UNDERCOVER_DASHBOARD", "")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[1] / "dashboard" / "dist"


def _not_found() -> JSONResponse:
    return JSONResponse({"detail": "Not Found"}, status_code=404)


def _dashboard_file(full_path: str) -> FileResponse | JSONResponse:
    """Serve a built file, or the dashboard page for any other non-API path."""
    if full_path == "api" or full_path.startswith("api/"):
        return _not_found()
    folder = _dashboard_dir().resolve()
    index = folder / "index.html"
    if not index.is_file():
        return _not_found()
    if full_path:
        candidate = (folder / full_path).resolve()
        if candidate.is_file() and candidate.is_relative_to(folder):
            return FileResponse(candidate)
    return FileResponse(index)


@asynccontextmanager
async def _lifespan(application: FastAPI):
    """Seed an empty database when a server starts. Importing the app does not."""
    if not is_seeded(application.state.engine):
        seed(application.state.engine)
    yield


def create_app(url: str | None = None) -> FastAPI:
    """Build the API. A running server seeds the database when it is empty."""
    engine = make_engine(url or database_url())
    application = FastAPI(title="UnderCover", lifespan=_lifespan)
    application.state.engine = engine
    application.state.jwks = jwks_client(supabase_url())
    application.state.openrouter_origin = openrouter_origin()
    application.include_router(router)
    application.add_api_route(
        "/{full_path:path}",
        _dashboard_file,
        methods=["GET"],
        response_model=None,
        include_in_schema=False,
    )

    @application.middleware("http")
    async def guard(request: Request, call_next):
        try:
            guard_request(request)
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        return await call_next(request)

    return application


app = create_app()
handler = Mangum(app, lifespan="off")
