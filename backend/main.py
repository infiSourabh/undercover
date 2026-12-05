"""The UnderCover backend."""

import logging
import os
from typing import Any

import httpx
from fastapi import APIRouter, BackgroundTasks, FastAPI, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import Engine

from backend.actions import (
    StoreError,
    has_decision,
    list_activity,
    pay,
    record_activity,
    set_status,
    sign_off,
    start_claim,
)
from backend.actions import decide as store_decide
from backend.db import database_url, is_seeded, make_engine, seed
from backend.payout import Benefit, Line, work_out_payout
from backend.runs import (
    create_run,
    current_run,
    put_summary,
    put_todos,
    release_claim,
)
from backend.store import (
    approval_limit,
    get_policy,
    get_policy_wording,
    instructions,
    list_claims,
    list_handlers,
    list_section_headings,
)
from backend.store import get_claim as load_claim
from backend.store import read_section as load_section
from backend.usage import record_time, record_usage

router = APIRouter()
logger = logging.getLogger(__name__)


class DecisionBody(BaseModel):
    outcome: str
    payout: float
    explanation: str
    policy_section: str


class SignOffBody(BaseModel):
    handler_id: str


class PaymentBody(BaseModel):
    amount: float


class ActivityBody(BaseModel):
    message: str
    status: str | None = None


class RunBody(BaseModel):
    thread_id: str


class StartBody(BaseModel):
    thread_id: str


class CreateRunBody(BaseModel):
    max_claims: int


class TodoItem(BaseModel):
    claim_id: str
    status: str


class TodosBody(BaseModel):
    items: list[TodoItem]


class SummaryBody(BaseModel):
    summary: str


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


def _db(request: Request) -> Engine:
    return request.app.state.engine


def _call(fn, *args):
    try:
        return fn(*args)
    except StoreError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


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
def get_activity(claim_id: str, request: Request) -> list[dict[str, str]]:
    """Return the activity on a claim, oldest first."""
    return _call(list_activity, _db(request), claim_id)


@router.post("/api/claims/{claim_id}/activity", operation_id="record_activity")
def post_activity(
    claim_id: str, body: ActivityBody, request: Request
) -> list[dict[str, str]]:
    """Append an activity line on a claim."""
    path = _db(request)
    if body.status == "in_progress":
        _call(set_status, path, claim_id, "in_progress")
    elif body.status == "waiting" and not has_decision(path, claim_id):
        _call(set_status, path, claim_id, "waiting")
    return _call(record_activity, path, claim_id, body.message)


@router.post("/api/claims/{claim_id}/decision", operation_id="decide_claim")
def decide_claim(claim_id: str, body: DecisionBody, request: Request) -> dict[str, Any]:
    """Record the agent's decision on a claim."""
    return _call(store_decide, _db(request), claim_id, body.model_dump())


@router.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(
    claim_id: str, body: SignOffBody, request: Request, tasks: BackgroundTasks
) -> dict[str, Any]:
    """Record a handler's sign-off, then ask the agent to pay the claim."""
    claim = _call(sign_off, _db(request), claim_id, body.handler_id)
    tasks.add_task(notify_agent, claim_id)
    return claim


def agent_url() -> str:
    """Return the address of the agent's service."""
    return os.getenv("UNDERCOVER_AGENT", "http://127.0.0.1:8002")


def notify_agent(claim_id: str) -> None:
    """Ask the agent to carry on a claim. The sign-off stands if it can't be reached."""
    try:
        httpx.post(f"{agent_url()}/claims/{claim_id}/resume", timeout=5)
    except httpx.HTTPError as exc:
        logger.warning("The agent could not be reached for %s: %s", claim_id, exc)


@router.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, body: PaymentBody, request: Request) -> dict[str, Any]:
    """Pay an approved claim when the payout rule allows it."""
    return _call(pay, _db(request), claim_id, body.amount)


@router.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def post_start(claim_id: str, body: StartBody, request: Request) -> dict[str, Any]:
    """Start a fresh attempt on a claim with a new thread."""
    return _call(start_claim, _db(request), claim_id, body.thread_id)


@router.post("/api/claims/{claim_id}/run", operation_id="run_claim")
def run_claim(claim_id: str, body: RunBody, request: Request) -> dict[str, str]:
    """Ask the agent's service to work one claim."""
    claim = load_claim(_db(request), claim_id)
    if claim is None:
        raise HTTPException(status_code=404, detail=f"Claim {claim_id} not found.")
    if claim["status"] in {"decided", "waiting_for_sign_off"}:
        raise HTTPException(
            status_code=409, detail="This claim is not waiting to be worked."
        )
    try:
        httpx.post(f"{agent_url()}/claims/{claim_id}/run", timeout=5)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="The agent isn't running.") from exc
    return {"status": "in_progress"}


@router.post("/api/runs", operation_id="create_run")
def post_run(body: CreateRunBody, request: Request) -> dict[str, Any]:
    """Store a queue run."""
    return create_run(_db(request), body.max_claims)


@router.get("/api/runs/current", operation_id="get_current_run")
def get_current_run(request: Request) -> dict[str, Any]:
    """Return the latest queue run."""
    return _call(current_run, _db(request))


@router.put("/api/runs/{run_id}/todos", operation_id="put_todos")
def post_todos(run_id: str, body: TodosBody, request: Request) -> dict[str, Any]:
    """Replace the to-do list for a run."""
    return _call(
        put_todos,
        _db(request),
        run_id,
        [item.model_dump() for item in body.items],
    )


@router.post("/api/runs/{run_id}/summary", operation_id="put_run_summary")
def post_summary(run_id: str, body: SummaryBody, request: Request) -> dict[str, Any]:
    """Store the summary for a run."""
    return _call(put_summary, _db(request), run_id, body.summary)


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


@router.post("/api/payouts", operation_id="work_out_payout")
def post_payout(body: PayoutBody, request: Request) -> dict[str, Any]:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    path = _db(request)
    policy = get_policy(path, body.policy_id)
    if policy is None:
        raise HTTPException(
            status_code=404, detail=f"Policy {body.policy_id} not found."
        )
    return dict(
        work_out_payout(
            policy, approval_limit(path), body.benefit, body.lines, body.paid_by_others
        )
    )


@router.get("/api/documents/{name}/sections", operation_id="list_sections")
def list_sections(name: str, request: Request) -> list[str]:
    """Return the section headings of the wording or the manual."""
    headings = list_section_headings(_db(request), name)
    if headings is None:
        raise HTTPException(status_code=404, detail=f"Document {name} not found.")
    return headings


@router.get(
    "/api/documents/{name}/sections/{heading:path}", operation_id="read_section"
)
def read_section(name: str, heading: str, request: Request) -> dict[str, str]:
    """Return one section of the wording or the manual."""
    text = load_section(_db(request), name, heading)
    if text is None:
        raise HTTPException(
            status_code=404, detail=f"Section {heading} not found in {name}."
        )
    return {"heading": heading, "text": text}


@router.get("/api/policy-wording", operation_id="get_policy_wording")
def policy_wording(request: Request) -> dict[str, str]:
    """Return the policy wording."""
    return {"wording": get_policy_wording(_db(request))}


@router.get("/api/instructions", operation_id="get_instructions")
def get_instructions() -> dict[str, str]:
    """Return the agent's instructions for the queue and for one claim."""
    return instructions()


@router.get("/api/handlers", operation_id="list_handlers")
def get_handlers(request: Request) -> list[dict[str, Any]]:
    """Return the claims handlers."""
    return list_handlers(_db(request))


def create_app(url: str | None = None) -> FastAPI:
    """Build the API, seeding the database when it is empty."""
    engine = make_engine(url or database_url())
    if not is_seeded(engine):
        seed(engine)
    application = FastAPI(title="UnderCover")
    application.state.engine = engine
    application.include_router(router)
    return application


app = create_app()
