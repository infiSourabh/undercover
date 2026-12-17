"""Conversations, turns, messages and steps for the Copilot sidebar."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, Row, insert, select, update

from backend.actions import StoreError, now
from backend.db import (
    conversations,
    copilot_messages,
    copilot_steps,
    copilot_turns,
)

TURN_LIMIT = timedelta(minutes=20)
MESSAGE_LIMIT = 4000
STEP_RESULT_LIMIT = 4000
WORKING = "working"
WAITING = "waiting_for_confirmation"
STEP_STATES = {"done", "refused", "failed"}
TURN_ENDS = {"done", "failed", "stopped"}
BUSY = "This conversation already has a turn in progress."
STALE = "That turn is no longer current."
INSTRUCTIONS_PATH = Path(__file__).resolve().parent / "instructions_copilot.md"


def copilot_instructions() -> str:
    """Return the Copilot's instructions file."""
    return INSTRUCTIONS_PATH.read_text(encoding="utf-8")


def create_conversation(
    engine: Engine, handler_id: str, message: str
) -> dict[str, Any]:
    """Open a conversation with the handler's first message and a working turn."""
    body = _message_body(message)
    conversation_id = f"copilot-{uuid.uuid4()}"
    turn_id = str(uuid.uuid4())
    stamped = now()
    with engine.begin() as conn:
        conn.execute(
            insert(conversations).values(
                conversation_id=conversation_id,
                handler_id=handler_id,
                title=body,
                current_turn_id=turn_id,
                created_at=stamped,
            )
        )
        _insert_turn(conn, turn_id, conversation_id, stamped)
        _insert_message(
            conn,
            {
                "conversation_id": conversation_id,
                "turn_id": turn_id,
                "role": "handler",
                "body": body,
                "created_at": stamped,
            },
        )
    return get_conversation(engine, conversation_id, handler_id)


def list_conversations(engine: Engine, handler_id: str) -> list[dict[str, Any]]:
    """Return this handler's conversations, newest first."""
    with engine.begin() as conn:
        rows = list(
            conn.execute(
                select(conversations).where(conversations.c.handler_id == handler_id)
            )
        )
        for row in rows:
            _expire_working(conn, row.conversation_id)
        listed = conn.execute(
            select(conversations, copilot_turns.c.status)
            .select_from(conversations)
            .outerjoin(
                copilot_turns,
                copilot_turns.c.turn_id == conversations.c.current_turn_id,
            )
            .where(conversations.c.handler_id == handler_id)
            .order_by(conversations.c.created_at.desc())
        )
        return [
            {
                "conversation_id": row.conversation_id,
                "title": row.title,
                "created_at": row.created_at,
                "status": row.status,
            }
            for row in listed
        ]


def get_conversation(
    engine: Engine, conversation_id: str, handler_id: str
) -> dict[str, Any]:
    """Return one conversation this handler owns, with messages, turn and steps."""
    with engine.begin() as conn:
        _owned(conn, conversation_id, handler_id)
        _expire_working(conn, conversation_id)
        return _payload(conn, conversation_id)


def add_message(
    engine: Engine, conversation_id: str, handler_id: str, message: str
) -> dict[str, Any]:
    """Open a new working turn when the current one has finished."""
    body = _message_body(message)
    turn_id = str(uuid.uuid4())
    stamped = now()
    with engine.begin() as conn:
        owned = _owned(conn, conversation_id, handler_id)
        _expire_working(conn, conversation_id)
        current = _turn(conn, owned.current_turn_id)
        if current.status == WORKING:
            raise StoreError(409, BUSY)
        if current.status == WAITING:
            raise StoreError(409, "Answer the confirmation first.")
        _insert_turn(conn, turn_id, conversation_id, stamped)
        _insert_message(
            conn,
            {
                "conversation_id": conversation_id,
                "turn_id": turn_id,
                "role": "handler",
                "body": body,
                "created_at": stamped,
            },
        )
        updated = conn.execute(
            update(conversations)
            .where(conversations.c.conversation_id == conversation_id)
            .where(conversations.c.current_turn_id == owned.current_turn_id)
            .values(current_turn_id=turn_id)
        )
        if updated.rowcount != 1:
            raise StoreError(409, BUSY)
    return get_conversation(engine, conversation_id, handler_id)


def start_step(
    engine: Engine, conversation_id: str, handler_id: str, body: dict[str, Any]
) -> dict[str, str]:
    """Store a working step on the current turn."""
    step_id = str(uuid.uuid4())
    stamped = now()
    with engine.begin() as conn:
        turn = _writable_turn(conn, conversation_id, handler_id, body["turn_id"])
        conn.execute(
            insert(copilot_steps).values(
                step_id=step_id,
                turn_id=turn.turn_id,
                name=body["name"],
                category=body["category"],
                input=body["input"],
                state=WORKING,
                result="",
                started_at=stamped,
                finished_at=None,
            )
        )
    return {"step_id": step_id}


def finish_step(
    engine: Engine,
    conversation_id: str,
    step_id: str,
    handler_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    """Finish a step on the current turn."""
    state = body["state"]
    if state not in STEP_STATES:
        raise StoreError(422, "State must be done, refused or failed.")
    result = str(body["result"])[:STEP_RESULT_LIMIT]
    with engine.begin() as conn:
        owned = _owned(conn, conversation_id, handler_id)
        step = conn.execute(
            select(copilot_steps).where(copilot_steps.c.step_id == step_id)
        ).first()
        if step is None:
            raise StoreError(404, f"Step {step_id} not found.")
        _writable_turn(conn, conversation_id, handler_id, step.turn_id)
        if step.turn_id != owned.current_turn_id:
            raise StoreError(409, STALE)
        conn.execute(
            update(copilot_steps)
            .where(copilot_steps.c.step_id == step_id)
            .values(state=state, result=result, finished_at=now())
        )
    return get_conversation(engine, conversation_id, handler_id)


def record_turn(
    engine: Engine, conversation_id: str, handler_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """Mark the current turn finished, failed or stopped, and store the answer."""
    status = body["status"]
    if status not in TURN_ENDS:
        raise StoreError(422, "Status must be done, failed or stopped.")
    answer = str(body["answer"])
    with engine.begin() as conn:
        turn = _writable_turn(conn, conversation_id, handler_id, body["turn_id"])
        conn.execute(
            update(copilot_turns)
            .where(copilot_turns.c.turn_id == turn.turn_id)
            .values(
                status=status,
                answer=answer,
                model_calls=int(body["model_calls"]),
                cost=float(body["cost"]),
                seconds=float(body["seconds"]),
                finished_at=now(),
            )
        )
        if answer:
            _insert_message(
                conn,
                {
                    "conversation_id": conversation_id,
                    "turn_id": turn.turn_id,
                    "role": "copilot",
                    "body": answer,
                    "created_at": now(),
                },
            )
    return get_conversation(engine, conversation_id, handler_id)


def pause_turn(
    engine: Engine, conversation_id: str, handler_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """Record a confirmation card and wait for the handler."""
    with engine.begin() as conn:
        turn = _writable_turn(conn, conversation_id, handler_id, body["turn_id"])
        conn.execute(
            update(copilot_turns)
            .where(copilot_turns.c.turn_id == turn.turn_id)
            .values(
                status=WAITING,
                card_claim_id=body["claim_id"],
                card_customer_name=body["customer_name"],
                card_amount=float(body["amount"]),
                card_reason=body["reason"],
            )
        )
    return get_conversation(engine, conversation_id, handler_id)


def answer_confirmation(
    engine: Engine, conversation_id: str, handler_id: str, accepted: bool
) -> str:
    """Accept the handler's answer on a waiting confirmation, once."""
    del accepted
    with engine.begin() as conn:
        owned = _owned(conn, conversation_id, handler_id)
        if owned.current_turn_id is None:
            raise StoreError(409, STALE)
        updated = conn.execute(
            update(copilot_turns)
            .where(copilot_turns.c.turn_id == owned.current_turn_id)
            .where(copilot_turns.c.status == WAITING)
            .values(status=WORKING, confirmation_answered_at=now())
        )
        if updated.rowcount != 1:
            raise StoreError(409, STALE)
        return str(owned.current_turn_id)


def _message_body(message: str) -> str:
    body = message.strip()
    if not body:
        raise StoreError(422, "A message is required.")
    if len(body) > MESSAGE_LIMIT:
        raise StoreError(422, "A message is at most 4,000 characters.")
    return body


def _insert_turn(
    conn: Connection, turn_id: str, conversation_id: str, stamped: str
) -> None:
    conn.execute(
        insert(copilot_turns).values(
            turn_id=turn_id,
            conversation_id=conversation_id,
            status=WORKING,
            turn_started_at=stamped,
            confirmation_answered_at=None,
            finished_at=None,
            answer="",
            model_calls=0,
            cost=0.0,
            seconds=0.0,
            card_claim_id=None,
            card_customer_name=None,
            card_amount=None,
            card_reason=None,
        )
    )


def _insert_message(conn: Connection, row: dict[str, str]) -> None:
    conn.execute(insert(copilot_messages).values(row))


def _owned(conn: Connection, conversation_id: str, handler_id: str) -> Row:
    row = conn.execute(
        select(conversations).where(
            conversations.c.conversation_id == conversation_id,
            conversations.c.handler_id == handler_id,
        )
    ).first()
    if row is None:
        raise StoreError(404, f"Conversation {conversation_id} not found.")
    return row


def _turn(conn: Connection, turn_id: str | None) -> Row:
    if not turn_id:
        raise StoreError(409, STALE)
    row = conn.execute(
        select(copilot_turns).where(copilot_turns.c.turn_id == turn_id)
    ).first()
    if row is None:
        raise StoreError(409, STALE)
    return row


def _writable_turn(
    conn: Connection, conversation_id: str, handler_id: str, turn_id: str
) -> Row:
    owned = _owned(conn, conversation_id, handler_id)
    if owned.current_turn_id != turn_id:
        raise StoreError(409, STALE)
    turn = _turn(conn, turn_id)
    if turn.status != WORKING:
        raise StoreError(409, STALE)
    return turn


def _expire_working(conn: Connection, conversation_id: str) -> None:
    rows = conn.execute(
        select(copilot_turns).where(
            copilot_turns.c.conversation_id == conversation_id,
            copilot_turns.c.status == WORKING,
        )
    )
    stamped = now()
    moment = datetime.now(UTC)
    for row in rows:
        if moment - _clock(row) <= TURN_LIMIT:
            continue
        conn.execute(
            update(copilot_turns)
            .where(copilot_turns.c.turn_id == row.turn_id)
            .where(copilot_turns.c.status == WORKING)
            .values(status="stopped", finished_at=stamped)
        )


def _clock(row: Row) -> datetime:
    stamp = row.confirmation_answered_at or row.turn_started_at
    parsed = datetime.fromisoformat(stamp)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _payload(conn: Connection, conversation_id: str) -> dict[str, Any]:
    conversation = conn.execute(
        select(conversations).where(conversations.c.conversation_id == conversation_id)
    ).one()
    messages = conn.execute(
        select(copilot_messages)
        .where(copilot_messages.c.conversation_id == conversation_id)
        .order_by(copilot_messages.c.id)
    )
    turn = _turn(conn, conversation.current_turn_id)
    steps = conn.execute(
        select(copilot_steps)
        .where(copilot_steps.c.turn_id == turn.turn_id)
        .order_by(copilot_steps.c.started_at, copilot_steps.c.step_id)
    )
    return {
        "conversation_id": conversation.conversation_id,
        "handler_id": conversation.handler_id,
        "title": conversation.title,
        "created_at": conversation.created_at,
        "messages": [
            {
                "role": row.role,
                "body": row.body,
                "turn_id": row.turn_id,
                "created_at": row.created_at,
            }
            for row in messages
        ],
        "turn": _turn_view(turn),
        "steps": [_step_view(row) for row in steps],
    }


def _turn_view(row: Row) -> dict[str, Any]:
    confirmation = None
    if row.status == WAITING:
        confirmation = {
            "claim_id": row.card_claim_id,
            "customer_name": row.card_customer_name,
            "amount": row.card_amount,
            "reason": row.card_reason,
        }
    return {
        "turn_id": row.turn_id,
        "status": row.status,
        "turn_started_at": row.turn_started_at,
        "confirmation_answered_at": row.confirmation_answered_at,
        "finished_at": row.finished_at,
        "answer": row.answer,
        "model_calls": row.model_calls,
        "cost": row.cost,
        "seconds": row.seconds,
        "confirmation": confirmation,
    }


def _step_view(row: Row) -> dict[str, Any]:
    return {
        "step_id": row.step_id,
        "turn_id": row.turn_id,
        "name": row.name,
        "category": row.category,
        "input": row.input,
        "state": row.state,
        "result": row.result,
        "started_at": row.started_at,
        "finished_at": row.finished_at,
    }
