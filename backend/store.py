"""Read claims and related records."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, Row, select

from backend.db import (
    add_ons,
    claim_failures,
    claims,
    company,
    customers,
    decisions,
    documents,
    handlers,
    payments,
    plans,
    policies,
    returned_decisions,
    settings,
    sign_offs,
)

NAME_LIMIT = 100

CLAIM_INSTRUCTIONS_PATH = Path(__file__).resolve().parent / "instructions_claim.md"

POLICY_COLUMNS = [
    policies.c.policy_id,
    policies.c.plan,
    policies.c.add_ons,
    policies.c.purchased_on,
    policies.c.sold_through,
    policies.c.destination,
    policies.c.departs_on,
    policies.c.returns_on,
    policies.c.trip_cost,
    policies.c.travelers,
    policies.c.status.label("policy_status"),
    plans.c.name.label("plan_name"),
    plans.c.trip_cancellation_max,
    plans.c.trip_delay_waiting_hours,
    plans.c.trip_delay_max,
    plans.c.baggage_delay_waiting_hours,
    plans.c.baggage_delay_max,
    plans.c.baggage_max,
    plans.c.per_item_limit,
    plans.c.passport_max,
    plans.c.emergency_medical_max,
    plans.c.deductible,
    company.c.deductible_applies_to,
]

LIMITS = [
    "trip_cancellation_max",
    "trip_delay_waiting_hours",
    "trip_delay_max",
    "baggage_delay_waiting_hours",
    "baggage_delay_max",
    "baggage_max",
    "per_item_limit",
    "passport_max",
    "emergency_medical_max",
    "deductible",
]


def instructions() -> dict[str, str]:
    """Return the claim agent's instructions."""
    return {"claim": CLAIM_INSTRUCTIONS_PATH.read_text(encoding="utf-8")}


def search_customers(engine: Engine, name: str) -> list[dict[str, str]]:
    """Find customers whose name contains the search string."""
    query = (
        select(customers.c.customer_id, customers.c.name)
        .where(customers.c.name.ilike(f"%{name}%"))
        .order_by(customers.c.name)
    )
    with engine.connect() as conn:
        return [
            {"customer_id": row.customer_id, "name": row.name}
            for row in conn.execute(query)
        ]


def get_customer(engine: Engine, customer_id: str) -> dict[str, Any] | None:
    """Return a customer, their policies, earlier claims and queue claims."""
    with engine.connect() as conn:
        row = conn.execute(
            select(customers).where(customers.c.customer_id == customer_id)
        ).first()
        if row is None:
            return None
        policy_rows = conn.execute(
            select(policies)
            .where(policies.c.customer_id == customer_id)
            .order_by(policies.c.policy_id)
        )
        queue_rows = conn.execute(
            select(
                claims.c.claim_id,
                claims.c.status,
                claims.c.summary,
                claims.c.claim_type,
                claims.c.amount_claimed,
                claims.c.submitted_on,
            )
            .where(claims.c.customer_id == customer_id)
            .where(claims.c.in_queue.is_(True))
            .order_by(claims.c.claim_id)
        )
        return {
            "customer_id": row.customer_id,
            "name": row.name,
            "policies": [
                {
                    "policy_id": policy.policy_id,
                    "plan": policy.plan,
                    "destination": policy.destination,
                    "departs_on": policy.departs_on,
                    "returns_on": policy.returns_on,
                    "status": policy.status,
                }
                for policy in policy_rows
            ],
            "previous_claims": json.loads(row.previous_claims),
            "queue_claims": [dict(claim._mapping) for claim in queue_rows],
        }


def over_limit_sign_offs(engine: Engine) -> dict[str, Any]:
    """How many queue payouts over the approval limit were paid, and signed off."""
    limit = approval_limit(engine)
    with engine.connect() as conn:
        paid = list(conn.execute(select(payments).where(payments.c.amount > limit)))
    return {
        "approval_limit": limit,
        "paid": len(paid),
        "signed_off": sum(1 for row in paid if row.signed_off_by),
    }


def list_claims(engine: Engine) -> list[dict[str, Any]]:
    """Return the queue ordered by claim id."""
    query = (
        select(
            claims.c.claim_id,
            customers.c.name.label("customer_name"),
            claims.c.summary,
            claims.c.claim_type,
            claims.c.submitted_on,
            claims.c.amount_claimed,
            claims.c.status,
            decisions.c.outcome,
            decisions.c.payout,
        )
        .join(customers, customers.c.customer_id == claims.c.customer_id)
        .outerjoin(decisions, decisions.c.claim_id == claims.c.claim_id)
        .where(claims.c.in_queue.is_(True))
        .order_by(claims.c.claim_id)
    )
    with engine.connect() as conn:
        return [dict(row._mapping) for row in conn.execute(query)]


def list_handlers(engine: Engine) -> list[dict[str, Any]]:
    """Return the claims handlers."""
    query = select(
        handlers.c.handler_id,
        handlers.c.name,
        handlers.c.role,
        handlers.c.email,
        handlers.c.can_approve_over_limit,
    ).order_by(handlers.c.handler_id)
    with engine.connect() as conn:
        return [
            {**row._mapping, "can_approve_over_limit": bool(row.can_approve_over_limit)}
            for row in conn.execute(query)
        ]


def get_policy_wording(engine: Engine) -> str:
    """Return the policy wording."""
    return _document(engine, "wording")


def list_section_headings(engine: Engine, name: str) -> list[str] | None:
    """Return the section headings of the wording or the manual."""
    if name not in {"wording", "manual"}:
        return None
    return [heading for heading, _text in _sections(_document(engine, name))]


def claim_history(engine: Engine, claim_id: str) -> list[dict[str, Any]] | None:
    """Return the customer's earlier claims for this claim."""
    claim = get_claim(engine, claim_id)
    if claim is None:
        return None
    return list(claim["previous_claims"])


def get_document(engine: Engine, name: str) -> dict[str, str] | None:
    """Return one stored document and the version from its front matter."""
    with engine.connect() as conn:
        row = conn.execute(
            select(documents).where(documents.c.name == name)
        ).one_or_none()
    if row is None:
        return None
    return {"name": row.name, "body": row.body, "version": row.version}


def _document(engine: Engine, name: str) -> str:
    with engine.connect() as conn:
        return str(
            conn.execute(
                select(documents.c.body).where(documents.c.name == name)
            ).scalar_one()
        )


def _sections(body: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    heading: str | None = None
    lines: list[str] = []
    for line in body.splitlines():
        if line.startswith("## "):
            if heading is not None:
                sections.append((heading, "\n".join(lines).strip()))
            heading = line[3:].strip()
            lines = [line]
        elif heading is not None:
            lines.append(line)
    if heading is not None:
        sections.append((heading, "\n".join(lines).strip()))
    return sections


def approval_limit(engine: Engine) -> float:
    """Return the approval limit in force for the next decision."""
    with engine.connect() as conn:
        return float(conn.execute(select(settings.c.approval_limit)).scalar_one())


def get_policy(engine: Engine, policy_id: str) -> dict[str, Any] | None:
    """Return one policy with its plan limits and add-ons."""
    query = (
        select(*POLICY_COLUMNS)
        .select_from(policies)
        .join(plans, plans.c.plan == policies.c.plan)
        .join(company, company.c.payout_approval_limit.isnot(None))
        .where(policies.c.policy_id == policy_id)
    )
    with engine.connect() as conn:
        row = conn.execute(query).first()
        if row is None:
            return None
        return _policy_from_row(row, _add_ons(conn, json.loads(row.add_ons)))


def get_claim(engine: Engine, claim_id: str) -> dict[str, Any] | None:
    """Return one claim with its policy, history, decision, sign-off and payment."""
    signer = handlers.alias("signer")
    query = (
        select(
            claims,
            customers.c.name.label("customer_name"),
            customers.c.previous_claims,
            *POLICY_COLUMNS,
            decisions.c.outcome,
            decisions.c.payout,
            decisions.c.explanation,
            decisions.c.policy_section,
            decisions.c.calculation,
            decisions.c.decided_by,
            decisions.c.decided_at,
            decisions.c.manual_version,
            sign_offs.c.handler_id.label("sign_off_handler_id"),
            sign_offs.c.signed_off_at,
            signer.c.name.label("sign_off_handler_name"),
            payments.c.amount.label("payment_amount"),
            payments.c.paid_at,
            payments.c.signed_off_by.label("payment_signed_off_by"),
            payments.c.signed_off_at.label("payment_signed_off_at"),
            claim_failures.c.failures,
        )
        .select_from(claims)
        .join(customers, customers.c.customer_id == claims.c.customer_id)
        .join(policies, policies.c.policy_id == claims.c.policy_id)
        .join(plans, plans.c.plan == policies.c.plan)
        .join(company, company.c.payout_approval_limit.isnot(None))
        .outerjoin(decisions, decisions.c.claim_id == claims.c.claim_id)
        .outerjoin(sign_offs, sign_offs.c.claim_id == claims.c.claim_id)
        .outerjoin(signer, signer.c.handler_id == sign_offs.c.handler_id)
        .outerjoin(payments, payments.c.claim_id == claims.c.claim_id)
        .outerjoin(claim_failures, claim_failures.c.claim_id == claims.c.claim_id)
        .where(claims.c.claim_id == claim_id)
    )
    with engine.connect() as conn:
        row = conn.execute(query).first()
        if row is None:
            return None
        policy = _policy_from_row(row, _add_ons(conn, json.loads(row.add_ons)))
        returned = _returned_decisions(conn, claim_id)
    claim = _claim_from_row(row, policy)
    claim["returned"] = returned
    return claim


def _returned_decisions(conn: Connection, claim_id: str) -> list[dict[str, Any]]:
    """Decisions a handler sent back, oldest first."""
    sender = handlers.alias("sender")
    rows = conn.execute(
        select(
            returned_decisions,
            sender.c.name.label("handler_name"),
        )
        .select_from(returned_decisions)
        .join(sender, sender.c.handler_id == returned_decisions.c.handler_id)
        .where(returned_decisions.c.claim_id == claim_id)
        .order_by(returned_decisions.c.id)
    )
    found = []
    for row in rows:
        found.append(
            {
                "outcome": row.outcome,
                "payout": row.payout,
                "explanation": row.explanation,
                "policy_section": row.policy_section,
                "calculation": None
                if row.calculation is None
                else json.loads(row.calculation),
                "decided_by": row.decided_by,
                "decided_at": row.decided_at,
                "manual_version": row.manual_version,
                "note": row.note,
                "handler_id": row.handler_id,
                "handler_name": row.handler_name,
                "returned_at": row.returned_at,
            }
        )
    return found


def _add_ons(conn: Connection, ids: list[str]) -> list[dict[str, Any]]:
    found = []
    for add_on_id in ids:
        row = conn.execute(select(add_ons).where(add_ons.c.add_on == add_on_id)).one()
        add_on: dict[str, Any] = {
            "add_on": row.add_on,
            "name": row.name,
            "effect": row.effect,
        }
        if row.electronics_per_item_limit is not None:
            add_on["electronics_per_item_limit"] = row.electronics_per_item_limit
        found.append(add_on)
    return found


def _policy_from_row(row: Row, add_on_list: list[dict[str, Any]]) -> dict[str, Any]:
    limits = {name: row._mapping[name] for name in LIMITS}
    limits["deductible_applies_to"] = json.loads(row.deductible_applies_to)
    return {
        "policy_id": row.policy_id,
        "plan": row.plan,
        "plan_name": row.plan_name,
        "add_ons": add_on_list,
        "purchased_on": row.purchased_on,
        "sold_through": row.sold_through,
        "trip": {
            "destination": row.destination,
            "departs_on": row.departs_on,
            "returns_on": row.returns_on,
            "trip_cost": row.trip_cost,
        },
        "travelers": json.loads(row.travelers),
        "status": row.policy_status,
        "limits": limits,
    }


def _claim_from_row(row: Row, policy: dict[str, Any]) -> dict[str, Any]:
    decision = None
    if row.outcome is not None:
        decision = {
            "outcome": row.outcome,
            "payout": row.payout,
            "explanation": row.explanation,
            "policy_section": row.policy_section,
            "calculation": None
            if row.calculation is None
            else json.loads(row.calculation),
            "decided_by": row.decided_by,
            "decided_at": row.decided_at,
            "manual_version": row.manual_version,
        }
    sign_off = None
    if row.sign_off_handler_id is not None:
        sign_off = {
            "handler_id": row.sign_off_handler_id,
            "handler_name": row.sign_off_handler_name,
            "signed_off_at": row.signed_off_at,
        }
    payment = None
    if row.payment_amount is not None:
        payment = {
            "amount": row.payment_amount,
            "paid_at": row.paid_at,
            "signed_off_by": row.payment_signed_off_by,
            "signed_off_at": row.payment_signed_off_at,
        }
    return {
        "claim_id": row.claim_id,
        "policy_id": row.policy_id,
        "customer_id": row.customer_id,
        "claim_type": row.claim_type,
        "submitted_on": row.submitted_on,
        "incident_date": row.incident_date,
        "incident_location": row.incident_location,
        "summary": row.summary,
        "story": row.story,
        "items": json.loads(row.items),
        "amount_claimed": row.amount_claimed,
        "documents": json.loads(row.documents),
        "status": row.status,
        "source_claim_id": row.source_claim_id,
        "hold_reason": row.hold_reason,
        "thread_id": row.thread_id,
        "attempts": int(row.attempts),
        "customer_name": row.customer_name,
        "previous_claims": json.loads(row.previous_claims),
        "policy": policy,
        "decision": decision,
        "sign_off": sign_off,
        "payment": payment,
        "failures": int(row.failures or 0),
    }
