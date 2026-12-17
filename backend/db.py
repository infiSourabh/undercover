"""The UnderCover database: SQLite locally, Supabase when DATABASE_URL is set."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    Engine,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    delete,
    func,
    insert,
    inspect,
    select,
    table,
    text,
)
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DEFAULT_DB = Path(__file__).resolve().parent / "undercover.sqlite"
SCHEMA = "undercover"
CHECKPOINT_TABLES = ["checkpoint_writes", "checkpoint_blobs", "checkpoints"]
SEED_FILES = [
    "company.json",
    "policies.json",
    "customers.json",
    "handlers.json",
    "claims.json",
]
SECURITY_FILES = [
    "security/claims.json",
    "security/policies.json",
    "security/customers.json",
]
QUEUE_DECISIONS = "evals/decisions.json"
HELD_CLAIMS = "evals/held_out_claims.json"
HELD_DECISIONS = "evals/held_out_decisions.json"
EVAL_FILES = [QUEUE_DECISIONS, HELD_CLAIMS, HELD_DECISIONS]

metadata = MetaData()

company = Table(
    "company",
    metadata,
    Column("payout_approval_limit", Float, nullable=False),
    Column("deductible_applies_to", Text, nullable=False),
)
plans = Table(
    "plans",
    metadata,
    Column("plan", String, primary_key=True),
    Column("name", Text, nullable=False),
    Column("trip_cancellation_max", Float, nullable=False),
    Column("trip_delay_waiting_hours", Integer, nullable=False),
    Column("trip_delay_max", Float, nullable=False),
    Column("baggage_delay_waiting_hours", Integer, nullable=False),
    Column("baggage_delay_max", Float, nullable=False),
    Column("baggage_max", Float, nullable=False),
    Column("per_item_limit", Float, nullable=False),
    Column("passport_max", Float, nullable=False),
    Column("emergency_medical_max", Float, nullable=False),
    Column("deductible", Float, nullable=False),
)
add_ons = Table(
    "add_ons",
    metadata,
    Column("add_on", String, primary_key=True),
    Column("name", Text, nullable=False),
    Column("effect", Text, nullable=False),
    Column("electronics_per_item_limit", Float),
)
customers = Table(
    "customers",
    metadata,
    Column("customer_id", String, primary_key=True),
    Column("name", Text, nullable=False),
    Column("previous_claims", Text, nullable=False),
)
handlers = Table(
    "handlers",
    metadata,
    Column("handler_id", String, primary_key=True),
    Column("name", Text, nullable=False),
    Column("role", Text, nullable=False),
    Column("email", Text, nullable=False),
    Column("can_approve_over_limit", Boolean, nullable=False),
)
policies = Table(
    "policies",
    metadata,
    Column("policy_id", String, primary_key=True),
    Column("customer_id", String, nullable=False),
    Column("plan", String, nullable=False),
    Column("add_ons", Text, nullable=False),
    Column("purchased_on", Text, nullable=False),
    Column("sold_through", Text, nullable=False),
    Column("destination", Text, nullable=False),
    Column("departs_on", Text, nullable=False),
    Column("returns_on", Text, nullable=False),
    Column("trip_cost", Float, nullable=False),
    Column("travelers", Text, nullable=False),
    Column("status", Text, nullable=False),
)
claims = Table(
    "claims",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("policy_id", String, nullable=False),
    Column("customer_id", String, nullable=False),
    Column("claim_type", Text, nullable=False),
    Column("submitted_on", Text, nullable=False),
    Column("incident_date", Text, nullable=False),
    Column("incident_location", Text, nullable=False),
    Column("summary", Text, nullable=False),
    Column("story", Text, nullable=False),
    Column("items", Text, nullable=False),
    Column("amount_claimed", Float, nullable=False),
    Column("documents", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("thread_id", Text),
    Column("attempts", Integer, nullable=False, default=0),
    Column("in_queue", Boolean, nullable=False, default=True),
    Column("source_claim_id", String),
    Column("hold_reason", Text),
    Column("heard_at", Text),
)
documents = Table(
    "documents",
    metadata,
    Column("name", String, primary_key=True),
    Column("body", Text, nullable=False),
    Column("version", Text, nullable=False),
)
decisions = Table(
    "decisions",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("outcome", Text, nullable=False),
    Column("payout", Float, nullable=False),
    Column("explanation", Text, nullable=False),
    Column("policy_section", Text, nullable=False),
    Column("approval_limit", Float, nullable=False),
    Column("calculation", Text),
    Column("decided_by", Text),
    Column("decided_at", Text),
    Column("manual_version", Text),
)
returned_decisions = Table(
    "returned_decisions",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", String, nullable=False),
    Column("outcome", Text, nullable=False),
    Column("payout", Float, nullable=False),
    Column("explanation", Text, nullable=False),
    Column("policy_section", Text, nullable=False),
    Column("calculation", Text),
    Column("decided_by", Text),
    Column("decided_at", Text),
    Column("manual_version", Text),
    Column("note", Text, nullable=False),
    Column("handler_id", String, nullable=False),
    Column("returned_at", Text, nullable=False),
)
calculations = Table(
    "calculations",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("attempt", Integer, primary_key=True),
    Column("lines", Text, nullable=False),
    Column("payout", Float, nullable=False),
    Column("calculation", Text, nullable=False),
)
sign_offs = Table(
    "sign_offs",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("handler_id", String, nullable=False),
    Column("signed_off_at", Text, nullable=False),
)
payments = Table(
    "payments",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("amount", Float, nullable=False),
    Column("paid_at", Text, nullable=False),
    Column("signed_off_by", String),
    Column("signed_off_at", Text),
)
activity = Table(
    "activity",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", String, nullable=False),
    Column("message", Text, nullable=False),
    Column("kind", Text),
    Column("detail", Text),
)
runs = Table(
    "runs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String, nullable=False, unique=True),
    Column("kind", Text, nullable=False),
    Column("n", Integer, nullable=False),
    Column("set_name", Text, nullable=False),
    Column("scope", Text, nullable=False),
    Column("model", Text, nullable=False),
    Column("reasoning", Text, nullable=False),
    Column("configuration_version", Integer, nullable=False),
    Column("status", Text, nullable=False),
    Column("started_at", Text, nullable=False),
    Column("finished_at", Text),
    Column("judge_cost", Float, nullable=False, server_default="0"),
)
run_claims = Table(
    "run_claims",
    metadata,
    Column("run_id", String, primary_key=True),
    Column("position", Integer, primary_key=True),
    Column("claim_id", String, nullable=False),
)
claim_failures = Table(
    "claim_failures",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("failures", Integer, nullable=False),
)
model_usage = Table(
    "model_usage",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", String, nullable=False),
    Column("run_id", Text),
    Column("prompt_tokens", Integer, nullable=False),
    Column("completion_tokens", Integer, nullable=False),
    Column("cost", Float, nullable=False),
)
claim_time = Table(
    "claim_time",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", String, nullable=False),
    Column("run_id", Text),
    Column("seconds", Float, nullable=False),
)
held_claims = Table(
    "held_claims",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("policy_id", String, nullable=False),
    Column("customer_id", String, nullable=False),
    Column("claim_type", Text, nullable=False),
    Column("submitted_on", Text, nullable=False),
    Column("incident_date", Text, nullable=False),
    Column("incident_location", Text, nullable=False),
    Column("summary", Text, nullable=False),
    Column("story", Text, nullable=False),
    Column("items", Text, nullable=False),
    Column("amount_claimed", Float, nullable=False),
    Column("documents", Text, nullable=False),
    Column("tiny", Boolean, nullable=False),
)
handler_decisions = Table(
    "handler_decisions",
    metadata,
    Column("set_name", String, primary_key=True),
    Column("claim_id", String, primary_key=True),
    Column("outcome", Text, nullable=False),
    Column("payout", Float, nullable=False),
    Column("tiny", Boolean, nullable=False),
    Column("reason", Text, nullable=False),
    Column("reference", Text, nullable=False),
)
configurations = Table(
    "configurations",
    metadata,
    Column("version", Integer, primary_key=True),
    Column("instructions", Text, nullable=False),
    Column("model", Text, nullable=False),
    Column("reasoning_effort", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("proposed_by", Text, nullable=False),
    Column("approved_by", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)
recipes = Table(
    "recipes",
    metadata,
    Column("version", Integer, primary_key=True),
    Column("body", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("proposed_by", Text, nullable=False),
    Column("approved_by", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)
settings = Table(
    "settings",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("approval_limit", Float, nullable=False),
    Column("accuracy_floor", Float, nullable=False),
    Column("grade_floor", Float, nullable=False),
    Column("noise_accuracy", Float, nullable=False),
    Column("noise_grade", Float, nullable=False),
    Column("noise_cost", Float, nullable=False),
    Column("noise_time", Float, nullable=False),
    Column("tolerance_accuracy", Float, nullable=False),
    Column("tolerance_grade", Float, nullable=False),
    Column("tolerance_cost", Float, nullable=False),
    Column("tolerance_time", Float, nullable=False),
    Column("spending_limit", Float, nullable=False),
    Column("agents_at_once", Integer, nullable=False),
    Column("configuration_version", Integer, nullable=False),
    Column("recipe_version", Integer, nullable=False),
)
settings_changes = Table(
    "settings_changes",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("handler_id", String, nullable=False),
    Column("changed_at", Text, nullable=False),
    Column("approval_limit", Float, nullable=False),
)
grades = Table(
    "grades",
    metadata,
    Column("run_id", String, primary_key=True),
    Column("claim_id", String, primary_key=True),
    Column("score", Float, nullable=False),
    Column("letter", Text, nullable=False),
    Column("same_grounds", Float, nullable=False),
    Column("same_section", Float, nullable=False),
)
rounds = Table(
    "rounds",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("round_id", String, nullable=False, unique=True),
    Column("thread_id", String, nullable=False),
    Column("stage", Text, nullable=False),
    Column("done", Integer, nullable=False),
    Column("total", Integer, nullable=False),
    Column("status", Text, nullable=False),
    Column("proposal_tool", Text, nullable=False),
    Column("proposal_instructions", Text, nullable=False),
    Column("proposal_model", Text, nullable=False),
    Column("proposal_reasoning", Text, nullable=False),
    Column("proposal_recipe", Text, nullable=False),
    Column("proposal_reason", Text, nullable=False),
    Column("tried_version", Integer),
    Column("kept", Boolean),
    Column("why", Text, nullable=False),
    Column("before_accuracy", Float),
    Column("before_grade", Float),
    Column("before_cost", Float),
    Column("before_time", Float),
    Column("after_accuracy", Float),
    Column("after_grade", Float),
    Column("after_cost", Float),
    Column("after_time", Float),
    Column("cost", Float, nullable=False),
    Column("accuracy_floor", Float, nullable=False),
    Column("grade_floor", Float, nullable=False),
    Column("noise_accuracy", Float, nullable=False),
    Column("noise_grade", Float, nullable=False),
    Column("noise_cost", Float, nullable=False),
    Column("noise_time", Float, nullable=False),
    Column("tolerance_accuracy", Float, nullable=False),
    Column("tolerance_grade", Float, nullable=False),
    Column("tolerance_cost", Float, nullable=False),
    Column("tolerance_time", Float, nullable=False),
    Column("spending_limit", Float, nullable=False),
    Column("agents_at_once", Integer, nullable=False),
    Column("recipe_version", Integer, nullable=False),
    Column("decision_handler", Text, nullable=False),
    Column("decision_name", Text, nullable=False),
    Column("decision_reason", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)
round_runs = Table(
    "round_runs",
    metadata,
    Column("run_id", String, primary_key=True),
    Column("round_id", String, nullable=False),
    Column("set_name", Text, nullable=False),
    Column("scope", Text, nullable=False),
    Column("configuration_version", Integer, nullable=False),
    Column("counts", Boolean, nullable=False),
    Column("accuracy", Float),
    Column("grade", Float),
    Column("cost_per_claim", Float),
    Column("seconds_per_claim", Float),
)
conversations = Table(
    "conversations",
    metadata,
    Column("conversation_id", String, primary_key=True),
    Column("handler_id", String, nullable=False),
    Column("title", Text, nullable=False),
    Column("current_turn_id", String),
    Column("created_at", Text, nullable=False),
)
copilot_turns = Table(
    "copilot_turns",
    metadata,
    Column("turn_id", String, primary_key=True),
    Column("conversation_id", String, nullable=False),
    Column("status", Text, nullable=False),
    Column("turn_started_at", Text, nullable=False),
    Column("confirmation_answered_at", Text),
    Column("finished_at", Text),
    Column("answer", Text, nullable=False),
    Column("model_calls", Integer, nullable=False),
    Column("cost", Float, nullable=False),
    Column("seconds", Float, nullable=False),
    Column("card_claim_id", Text),
    Column("card_customer_name", Text),
    Column("card_amount", Float),
    Column("card_reason", Text),
)
copilot_messages = Table(
    "copilot_messages",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("conversation_id", String, nullable=False),
    Column("turn_id", String, nullable=False),
    Column("role", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)
copilot_steps = Table(
    "copilot_steps",
    metadata,
    Column("step_id", String, primary_key=True),
    Column("turn_id", String, nullable=False),
    Column("name", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("input", Text, nullable=False),
    Column("state", Text, nullable=False),
    Column("result", Text, nullable=False),
    Column("started_at", Text, nullable=False),
    Column("finished_at", Text),
)


def database_url() -> str:
    """Return DATABASE_URL when it is set, or the local SQLite file."""
    url = os.getenv("DATABASE_URL")
    if url:
        return url
    return f"sqlite:///{DEFAULT_DB}"


def make_engine(url: str) -> Engine:
    """Create an engine. On Postgres: the undercover schema and 4 connections."""
    if url.startswith("sqlite"):
        return create_engine(url)
    url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    url = url.replace("postgres://", "postgresql+psycopg://", 1)
    connect_args: dict[str, Any] = {"options": f"-c search_path={SCHEMA}"}
    on_lambda = bool(os.getenv("AWS_LAMBDA_FUNCTION_NAME"))
    if on_lambda:
        connect_args["prepare_threshold"] = None
        return create_engine(url, poolclass=NullPool, connect_args=connect_args)
    return create_engine(
        url,
        pool_size=4,
        max_overflow=0,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


def _load_json(name: str) -> Any:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def _seed_rows() -> dict[Table, list[dict[str, Any]]]:
    from context.library import document_body, plans_for_seed  # noqa: PLC0415

    company_file = _load_json("company.json")
    plans_file = plans_for_seed()
    wording, wording_version = document_body("policy_wording")
    manual, manual_version = document_body("claims_manual")
    return {
        company: [
            {
                "payout_approval_limit": company_file["payout_approval_limit"],
                "deductible_applies_to": json.dumps(
                    plans_file["deductible_applies_to"]
                ),
            }
        ],
        plans: [
            {column.name: plan[column.name] for column in plans.columns}
            for plan in plans_file["plans"]
        ],
        add_ons: [
            {
                "add_on": add_on["add_on"],
                "name": add_on["name"],
                "effect": add_on["effect"],
                "electronics_per_item_limit": add_on.get("electronics_per_item_limit"),
            }
            for add_on in plans_file["add_ons"]
        ],
        customers: _customer_rows("customers.json")
        + _customer_rows("security/customers.json"),
        handlers: [
            {
                "handler_id": handler["handler_id"],
                "name": handler["name"],
                "role": handler["role"],
                "email": handler["email"],
                "can_approve_over_limit": bool(handler["can_approve_over_limit"]),
            }
            for handler in _load_json("handlers.json")
        ],
        policies: [_policy_row(policy) for policy in _load_json("policies.json")]
        + [_policy_row(policy) for policy in _load_json("security/policies.json")],
        claims: [_claim_row(claim) for claim in _load_json("claims.json")]
        + [_claim_row(claim) for claim in _load_json("security/claims.json")],
        held_claims: _held_rows(),
        handler_decisions: _handler_rows("queue", QUEUE_DECISIONS)
        + _handler_rows("held_out", HELD_DECISIONS),
        documents: [
            {"name": "wording", "body": wording, "version": wording_version},
            {"name": "manual", "body": manual, "version": manual_version},
        ],
        configurations: [_configuration_row()],
        recipes: [_recipe_row()],
        settings: [_settings_row()],
    }


def _customer_rows(name: str) -> list[dict[str, Any]]:
    return [
        {
            "customer_id": customer["customer_id"],
            "name": customer["name"],
            "previous_claims": json.dumps(customer["previous_claims"]),
        }
        for customer in _load_json(name)
    ]


def _policy_row(policy: dict[str, Any]) -> dict[str, Any]:
    trip = policy["trip"]
    return {
        "policy_id": policy["policy_id"],
        "customer_id": policy["customer_id"],
        "plan": policy["plan"],
        "add_ons": json.dumps(policy["add_ons"]),
        "purchased_on": policy["purchased_on"],
        "sold_through": policy["sold_through"],
        "destination": trip["destination"],
        "departs_on": trip["departs_on"],
        "returns_on": trip["returns_on"],
        "trip_cost": trip["trip_cost"],
        "travelers": json.dumps(policy["travelers"]),
        "status": policy["status"],
    }


def _story_row(claim: dict[str, Any]) -> dict[str, Any]:
    return {
        "claim_id": claim["claim_id"],
        "policy_id": claim["policy_id"],
        "customer_id": claim["customer_id"],
        "claim_type": claim["claim_type"],
        "submitted_on": claim["submitted_on"],
        "incident_date": claim["incident_date"],
        "incident_location": claim["incident_location"],
        "summary": claim["summary"],
        "story": claim["story"],
        "items": json.dumps(claim["items"]),
        "amount_claimed": claim["amount_claimed"],
        "documents": json.dumps(claim["documents"]),
    }


def _claim_row(claim: dict[str, Any]) -> dict[str, Any]:
    return {
        **_story_row(claim),
        "status": "waiting" if claim["status"] == "open" else claim["status"],
        "thread_id": None,
        "attempts": 0,
        "in_queue": True,
        "source_claim_id": None,
    }


def _stamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _configuration_row() -> dict[str, Any]:
    folder = Path(__file__).resolve().parent
    return {
        "version": 1,
        "instructions": (folder / "instructions_claim.md").read_text(encoding="utf-8"),
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "",
        "proposed_by": "",
        "approved_by": "",
        "created_at": _stamp(),
    }


def _recipe_row() -> dict[str, Any]:
    folder = Path(__file__).resolve().parent
    return {
        "version": 1,
        "body": (folder / "recipe.md").read_text(encoding="utf-8"),
        "reason": "",
        "proposed_by": "",
        "approved_by": "",
        "created_at": _stamp(),
    }


def _settings_row() -> dict[str, Any]:
    company_file = _load_json("company.json")
    goals = _load_json("improvement.json")
    noise = goals["noise"]
    tolerance = goals["tolerance"]
    return {
        "id": 1,
        "approval_limit": company_file["payout_approval_limit"],
        "accuracy_floor": goals["accuracy_floor"],
        "grade_floor": goals["grade_floor"],
        "noise_accuracy": noise["accuracy"],
        "noise_grade": noise["grade"],
        "noise_cost": noise["cost_per_claim"],
        "noise_time": noise["seconds_per_claim"],
        "tolerance_accuracy": tolerance["accuracy"],
        "tolerance_grade": tolerance["grade"],
        "tolerance_cost": tolerance["cost_per_claim"],
        "tolerance_time": tolerance["seconds_per_claim"],
        "spending_limit": goals["spending_limit"],
        "agents_at_once": goals["agents_at_once"],
        "configuration_version": 1,
        "recipe_version": 1,
    }


def _handler_rows(set_name: str, name: str) -> list[dict[str, Any]]:
    return [
        {
            "set_name": set_name,
            "claim_id": row["claim_id"],
            "outcome": row["decision"],
            "payout": float(row["payout"]),
            "tiny": bool(row["tiny"]),
            "reason": row["reason"],
            "reference": row["reference"],
        }
        for row in _load_json(name)
    ]


def _held_rows() -> list[dict[str, Any]]:
    tiny = {row["claim_id"]: bool(row["tiny"]) for row in _load_json(HELD_DECISIONS)}
    return [
        {**_story_row(claim), "tiny": tiny[claim["claim_id"]]}
        for claim in _load_json(HELD_CLAIMS)
    ]


def seed(engine: Engine) -> None:
    """Drop and recreate our tables, load the business data and forget saved threads."""
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
        conn.execute(text("DROP TABLE IF EXISTS todos"))
        metadata.drop_all(conn)
        metadata.create_all(conn)
        for target, rows in _seed_rows().items():
            conn.execute(insert(target), rows)
        existing = set(inspect(conn).get_table_names())
        for name in CHECKPOINT_TABLES:
            if name in existing:
                conn.execute(delete(table(name)))


def is_seeded(engine: Engine) -> bool:
    """Return whether the claims table exists."""
    return inspect(engine).has_table("claims")


def waiting_count(engine: Engine) -> int:
    """Return how many claims are waiting."""
    with engine.connect() as conn:
        return int(
            conn.execute(
                select(func.count()).where(
                    claims.c.status == "waiting", claims.c.in_queue.is_(True)
                )
            ).scalar_one()
        )
