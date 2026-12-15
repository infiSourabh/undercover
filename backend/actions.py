"""Record decisions, sign-off, payment and activity."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Engine, Row, delete, insert, select, update

from backend.db import (
    activity,
    calculations,
    claims,
    decisions,
    documents,
    handlers,
    payments,
    returned_decisions,
    settings,
    sign_offs,
)
from backend.store import get_claim


class StoreError(Exception):
    """An API error from a store operation."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def usd(amount: float) -> str:
    """Format an amount as US dollars with cents."""
    return f"${amount:,.2f}"


def now() -> str:
    """Return the time now in UTC, as ISO 8601."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def _claim_row(conn: Connection, claim_id: str) -> Row:
    row = conn.execute(select(claims).where(claims.c.claim_id == claim_id)).first()
    if row is None:
        raise StoreError(404, f"Claim {claim_id} not found.")
    return row


def _one(conn: Connection, table, claim_id: str) -> Row | None:
    return conn.execute(select(table).where(table.c.claim_id == claim_id)).first()


def _append(
    conn: Connection,
    claim_id: str,
    message: str,
    kind: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        insert(activity).values(
            claim_id=claim_id,
            message=message,
            kind=kind,
            detail=None if detail is None else json.dumps(detail),
        )
    )


def _set_status(conn: Connection, claim_id: str, status: str) -> None:
    conn.execute(
        update(claims).where(claims.c.claim_id == claim_id).values(status=status)
    )


def _limit(conn: Connection) -> float:
    return float(conn.execute(select(settings.c.approval_limit)).scalar_one())


def _bound(decision: Row | None) -> float:
    if decision is None:
        return 0
    return float(decision.approval_limit)


def _saved_claim(engine: Engine, claim_id: str) -> dict[str, Any]:
    claim = get_claim(engine, claim_id)
    if claim is None:
        raise StoreError(404, f"Claim {claim_id} not found.")
    return claim


def _same(a: float, b: float) -> bool:
    return round(float(a), 2) == round(float(b), 2)


def _decide_error(claim: Row, outcome: str, payout: float) -> str | None:
    if claim.status == "decided":
        return "This claim is already decided."
    if outcome not in {"approve", "decline", "refer"}:
        return "Outcome must be approve, decline or refer."
    return None


def _status_after_decision(outcome: str, payout: float, limit: float) -> str:
    if outcome != "approve":
        return "decided"
    if round(payout, 2) > limit:
        return "waiting_for_sign_off"
    return "in_progress"


def _decision_message(outcome: str, payout: float) -> str:
    if outcome == "approve":
        return f"Approved {usd(payout)}."
    if outcome == "decline":
        return "Declined."
    return "Referred."


def _pay_error(
    decision: Row | None, amount: float, sign_off: Row | None, limit: float
) -> str | None:
    if decision is None or decision.outcome != "approve":
        return "This claim has no approved payout."
    if not _same(amount, decision.payout):
        return "The amount must match the approved payout."
    if round(float(decision.payout), 2) > limit and sign_off is None:
        return "The payout needs a handler's sign-off."
    return None


def _sign_off_error(
    decision: Row | None,
    existing: Row | None,
    handler: Row,
    limit: float,
    gateway: bool,
) -> str | None:
    if existing is not None:
        return "This claim already has a sign-off."
    if decision is None or decision.outcome != "approve":
        return "Sign-off needs an approved payout over the limit."
    if not gateway and round(float(decision.payout), 2) <= limit:
        return "Sign-off is only for payouts over the limit."
    if not handler.can_approve_over_limit:
        return "This handler cannot approve over the limit."
    return None


def decide(engine: Engine, claim_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Store a decision. A repeat of the stored decision is done; another is refused."""
    outcome = str(body["outcome"])
    payout = float(body["payout"])
    with engine.begin() as conn:
        claim = _claim_row(conn, claim_id)
        existing = _one(conn, decisions, claim_id)
        if existing is not None:
            if existing.outcome == outcome and _same(existing.payout, payout):
                return _saved_claim(engine, claim_id)
            raise StoreError(409, "This claim already has a decision.")
        error = _decide_error(claim, outcome, payout)
        if error:
            raise StoreError(409, error)
        stored = _calculation_for(conn, claim_id, int(claim.attempts), outcome, payout)
        conn.execute(
            insert(decisions).values(
                claim_id=claim_id,
                outcome=outcome,
                payout=payout,
                explanation=body["explanation"],
                policy_section=body["policy_section"],
                approval_limit=_limit(conn),
                calculation=None if stored is None else json.dumps(stored),
                decided_by=body["decided_by"],
                decided_at=now(),
                manual_version=_manual_version(conn),
            )
        )
        _set_status(
            conn, claim_id, _status_after_decision(outcome, payout, _limit(conn))
        )
        _append(conn, claim_id, _decision_message(outcome, payout))
    return _saved_claim(engine, claim_id)


def save_calculation(
    engine: Engine, claim_id: str, lines: list[dict[str, Any]], result: dict[str, Any]
) -> None:
    """Keep the latest calculation for this claim's current attempt."""
    with engine.begin() as conn:
        attempt = conn.execute(
            select(claims.c.attempts).where(claims.c.claim_id == claim_id)
        ).scalar_one_or_none()
        if attempt is None:
            raise StoreError(404, f"Claim {claim_id} not found.")
        conn.execute(
            delete(calculations).where(
                calculations.c.claim_id == claim_id,
                calculations.c.attempt == attempt,
            )
        )
        conn.execute(
            insert(calculations).values(
                claim_id=claim_id,
                attempt=attempt,
                lines=json.dumps(lines),
                payout=result["payout"],
                calculation=json.dumps(result["calculation"]),
            )
        )


def _calculation_for(
    conn: Connection, claim_id: str, attempt: int, outcome: str, payout: float
) -> dict[str, Any] | None:
    if outcome != "approve":
        return None
    row = conn.execute(
        select(calculations).where(
            calculations.c.claim_id == claim_id,
            calculations.c.attempt == attempt,
        )
    ).one_or_none()
    if row is None:
        raise StoreError(422, "Section 14 needs a calculation for this attempt.")
    if not _same(row.payout, payout):
        raise StoreError(422, "Section 14: the payout must match the calculation.")
    return {
        "lines": json.loads(row.lines),
        "payout": row.payout,
        "calculation": json.loads(row.calculation),
    }


def _manual_version(conn: Connection) -> str:
    return str(
        conn.execute(
            select(documents.c.version).where(documents.c.name == "manual")
        ).scalar_one()
    )


def pay(engine: Engine, claim_id: str, amount: float) -> dict[str, Any]:
    """Record a payment when the payout rule allows it. A repeat is done."""
    with engine.begin() as conn:
        _claim_row(conn, claim_id)
        payment = _one(conn, payments, claim_id)
        if payment is not None:
            if _same(payment.amount, amount):
                return _saved_claim(engine, claim_id)
            raise StoreError(409, "This claim is already paid.")
        sign_off = _one(conn, sign_offs, claim_id)
        decision = _one(conn, decisions, claim_id)
        error = _pay_error(decision, amount, sign_off, _bound(decision))
        if error:
            blocked = error[0].lower() + error[1:]
            _append(conn, claim_id, f"Payment of {usd(amount)} blocked: {blocked}")
    if error:
        raise StoreError(409, error)
    with engine.begin() as conn:
        conn.execute(
            insert(payments).values(
                claim_id=claim_id,
                amount=amount,
                paid_at=now(),
                signed_off_by=None if sign_off is None else sign_off.handler_id,
                signed_off_at=None if sign_off is None else sign_off.signed_off_at,
            )
        )
        _set_status(conn, claim_id, "decided")
        _append(conn, claim_id, f"Paid {usd(amount)}.")
    return _saved_claim(engine, claim_id)


def sign_off(engine: Engine, claim_id: str, handler_id: str) -> dict[str, Any]:
    """Record a handler's sign-off and pay the approved payout."""
    with engine.begin() as conn:
        claim = _claim_row(conn, claim_id)
        if claim.source_claim_id is not None:
            raise StoreError(409, "An evaluation copy can't be signed off.")
        handler = conn.execute(
            select(handlers).where(handlers.c.handler_id == handler_id)
        ).first()
        if handler is None:
            raise StoreError(404, f"Handler {handler_id} not found.")
        decision = _one(conn, decisions, claim_id)
        error = _sign_off_error(
            decision,
            _one(conn, sign_offs, claim_id),
            handler,
            _bound(decision),
            claim.hold_reason == "gateway",
        )
        if error or decision is None:
            raise StoreError(
                409, error or "Sign-off needs an approved payout over the limit."
            )
        payout = float(decision.payout)
        signed_at = now()
        _move(
            conn,
            claim_id,
            "waiting_for_sign_off",
            "This claim is not waiting for sign-off.",
            status="decided",
        )
        conn.execute(
            insert(sign_offs).values(
                claim_id=claim_id, handler_id=handler_id, signed_off_at=signed_at
            )
        )
        conn.execute(
            insert(payments).values(
                claim_id=claim_id,
                amount=payout,
                paid_at=signed_at,
                signed_off_by=handler_id,
                signed_off_at=signed_at,
            )
        )
        _append(conn, claim_id, f"{handler.name} signed off.")
        _append(conn, claim_id, f"Paid {usd(payout)}.")
    return _saved_claim(engine, claim_id)


def _move(
    conn: Connection, claim_id: str, expected: str, message: str, **values: Any
) -> None:
    """Update a claim only while it still has the expected status."""
    updated = conn.execute(
        update(claims)
        .where(claims.c.claim_id == claim_id)
        .where(claims.c.status == expected)
        .values(**values)
    )
    if updated.rowcount != 1:
        raise StoreError(409, message)


def send_back(
    engine: Engine, claim_id: str, handler_id: str, note: str
) -> dict[str, Any]:
    """Keep the decision with the note and send the claim back to the queue."""
    with engine.begin() as conn:
        claim = _claim_row(conn, claim_id)
        if claim.source_claim_id is not None:
            raise StoreError(409, "An evaluation copy can't be signed off.")
        handler = conn.execute(
            select(handlers).where(handlers.c.handler_id == handler_id)
        ).first()
        if handler is None:
            raise StoreError(404, f"Handler {handler_id} not found.")
        decision = _one(conn, decisions, claim_id)
        error = _sign_off_error(
            decision,
            _one(conn, sign_offs, claim_id),
            handler,
            _bound(decision),
            claim.hold_reason == "gateway",
        )
        if error or decision is None:
            raise StoreError(
                409, error or "Sign-off needs an approved payout over the limit."
            )
        _move(
            conn,
            claim_id,
            "waiting_for_sign_off",
            "This claim is not waiting for sign-off.",
            status="sent_back",
        )
        conn.execute(
            insert(returned_decisions).values(
                claim_id=claim_id,
                outcome=decision.outcome,
                payout=decision.payout,
                explanation=decision.explanation,
                policy_section=decision.policy_section,
                calculation=decision.calculation,
                decided_by=decision.decided_by,
                decided_at=decision.decided_at,
                manual_version=decision.manual_version,
                note=note,
                handler_id=handler_id,
                returned_at=now(),
            )
        )
        conn.execute(delete(decisions).where(decisions.c.claim_id == claim_id))
        _append(conn, claim_id, f"{handler.name} sent the decision back: {note}")
    return _saved_claim(engine, claim_id)


def take_claim(engine: Engine, claim_id: str) -> dict[str, Any]:
    """Take a sent-back claim. Only the first caller gets it."""
    with engine.begin() as conn:
        _claim_row(conn, claim_id)
        _move(
            conn,
            claim_id,
            "sent_back",
            "This claim is not waiting to be taken.",
            status="in_progress",
            heard_at=now(),
        )
    return _saved_claim(engine, claim_id)


def report_progress(engine: Engine, kind: str, subject_id: str) -> None:
    """Record that a resume is still working this claim."""
    if kind != "claim":
        raise StoreError(422, "Only a claim can be reported.")
    with engine.begin() as conn:
        updated = conn.execute(
            update(claims).where(claims.c.claim_id == subject_id).values(heard_at=now())
        )
        if updated.rowcount != 1:
            raise StoreError(404, f"Claim {subject_id} not found.")


def hold_for_gateway(engine: Engine, claim_id: str) -> dict[str, Any]:
    """Move an approved, unpaid claim in progress to waiting for sign-off."""
    with engine.begin() as conn:
        claim = _claim_row(conn, claim_id)
        decision = _one(conn, decisions, claim_id)
        payment = _one(conn, payments, claim_id)
        approved = decision is not None and decision.outcome == "approve"
        if claim.status != "in_progress" or not approved or payment is not None:
            raise StoreError(
                409,
                "Only an approved, unpaid claim in progress can wait for the Gateway.",
            )
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == claim_id)
            .values(status="waiting_for_sign_off", hold_reason="gateway")
        )
    return _saved_claim(engine, claim_id)


def start_claim(engine: Engine, claim_id: str, thread_id: str) -> dict[str, Any]:
    """Start a fresh attempt on a claim with a new thread."""
    with engine.begin() as conn:
        claim = _claim_row(conn, claim_id)
        if claim.status in {"decided", "waiting_for_sign_off"}:
            raise StoreError(409, "This claim is not waiting to be worked.")
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == claim_id)
            .values(
                status="in_progress",
                thread_id=thread_id,
                attempts=claim.attempts + 1,
            )
        )
        _append(conn, claim_id, "Started work on this claim.")
    return _saved_claim(engine, claim_id)


def list_activity(engine: Engine, claim_id: str) -> list[dict[str, Any]]:
    """Return activity lines for a claim, oldest first."""
    with engine.connect() as conn:
        _claim_row(conn, claim_id)
        rows = conn.execute(
            select(activity.c.message, activity.c.kind, activity.c.detail)
            .where(activity.c.claim_id == claim_id)
            .order_by(activity.c.id)
        )
        return [
            {
                "message": row.message,
                "kind": row.kind,
                "detail": None if row.detail is None else json.loads(row.detail),
            }
            for row in rows
        ]


def record_activity(
    engine: Engine,
    claim_id: str,
    message: str,
    kind: str | None = None,
    detail: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Append an activity line."""
    with engine.begin() as conn:
        _claim_row(conn, claim_id)
        _append(conn, claim_id, message, kind, detail)
    return list_activity(engine, claim_id)


def set_status(engine: Engine, claim_id: str, status: str) -> None:
    """Set a claim's status."""
    with engine.begin() as conn:
        _claim_row(conn, claim_id)
        _set_status(conn, claim_id, status)


def has_decision(engine: Engine, claim_id: str) -> bool:
    """Return whether a decision has been recorded."""
    with engine.connect() as conn:
        return _one(conn, decisions, claim_id) is not None
