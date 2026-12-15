"""A round of improvement. The claim agent has no way into this module."""

from __future__ import annotations

import difflib
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Engine, func, insert, select, update

from backend.actions import StoreError, now
from backend.db import (
    configurations,
    decisions,
    grades,
    handler_decisions,
    model_usage,
    recipes,
    round_runs,
    rounds,
    run_claims,
    runs,
    settings,
)
from backend.rule import RULE, keep_or_roll_back
from backend.settings import models_allowed

STOPPED = "This round is stopped."
LIMIT_WHY = "the spending limit stopped it"


def create_round(engine: Engine, thread_id: str) -> dict[str, Any]:
    """Open a round on the settings as they stand now."""
    round_id = str(uuid.uuid4())
    with engine.begin() as conn:
        row = conn.execute(select(settings)).one()
        conn.execute(
            insert(rounds).values(
                round_id=round_id,
                thread_id=thread_id,
                stage="First evaluations, 0 of 3",
                done=0,
                total=3,
                status="open",
                proposal_tool="",
                proposal_instructions="",
                proposal_model="",
                proposal_reasoning="",
                proposal_recipe="",
                proposal_reason="",
                why="",
                cost=0,
                accuracy_floor=row.accuracy_floor,
                grade_floor=row.grade_floor,
                noise_accuracy=row.noise_accuracy,
                noise_grade=row.noise_grade,
                noise_cost=row.noise_cost,
                noise_time=row.noise_time,
                tolerance_accuracy=row.tolerance_accuracy,
                tolerance_grade=row.tolerance_grade,
                tolerance_cost=row.tolerance_cost,
                tolerance_time=row.tolerance_time,
                spending_limit=row.spending_limit,
                agents_at_once=row.agents_at_once,
                recipe_version=row.recipe_version,
                decision_handler="",
                decision_name="",
                decision_reason="",
                created_at=now(),
            )
        )
    return get_round(engine, round_id)


def record_round(engine: Engine, round_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Store the stage the service reports. A stopped round refuses it."""
    with engine.begin() as conn:
        row = _open_for_write(conn, round_id)
        if row.status == "stopped":
            raise StoreError(409, STOPPED)
        conn.execute(
            update(rounds)
            .where(rounds.c.round_id == round_id)
            .values(
                stage=body["stage"],
                done=body["done"],
                total=body["of"],
                proposal_tool=body["tool"],
                proposal_instructions=body["instructions"],
                proposal_model=body["model"],
                proposal_reasoning=body["reasoning_effort"],
                proposal_recipe=body["recipe"],
                proposal_reason=body["reason"],
                status="finished" if body["stage"] == "Finished" else row.status,
            )
        )
    return get_round(engine, round_id)


def stop_round(engine: Engine, round_id: str) -> dict[str, Any]:
    """Stop a round. A verdict already recorded stays, and the version stays."""
    with engine.begin() as conn:
        row = _require(conn, round_id)
        stage = (
            "Stopped after the verdict"
            if row.kept is not None
            else ("Stopped before the verdict")
        )
        conn.execute(
            update(rounds)
            .where(rounds.c.round_id == round_id)
            .values(status="stopped", stage=stage)
        )
    return get_round(engine, round_id)


def stop_open_rounds(engine: Engine) -> dict[str, str]:
    """Mark every open round as stopped."""
    with engine.begin() as conn:
        rows = conn.execute(select(rounds).where(rounds.c.status == "open")).all()
        for row in rows:
            stage = (
                "Stopped after the verdict"
                if row.kept is not None
                else "Stopped before the verdict"
            )
            conn.execute(
                update(rounds)
                .where(rounds.c.round_id == row.round_id)
                .values(status="stopped", stage=stage)
            )
    return {"status": "stopped"}


def record_decision(
    engine: Engine, round_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """Store who approved or rejected. The service calls this after it accepts."""
    with engine.begin() as conn:
        _open_for_write(conn, round_id)
        conn.execute(
            update(rounds)
            .where(rounds.c.round_id == round_id)
            .values(
                decision_handler=body["handler_id"],
                decision_name=body["decision"],
                decision_reason=body["reason"],
                proposal_tool="",
            )
        )
    return get_round(engine, round_id)


def save_configuration(engine: Engine, body: dict[str, Any]) -> dict[str, Any]:
    """Store a new version. It is not current until a verdict keeps it."""
    with engine.begin() as conn:
        version = _next_version(conn, configurations.c.version)
        conn.execute(
            insert(configurations).values(
                version=version,
                instructions=body["instructions"],
                model=body["model"],
                reasoning_effort=body["reasoning_effort"],
                reason=body["reason"],
                proposed_by=body["handler_id"],
                approved_by=body["handler_id"],
                created_at=now(),
            )
        )
        conn.execute(
            update(rounds)
            .where(rounds.c.status == "open")
            .values(tried_version=version)
        )
    return {"version": version}


def save_recipe(engine: Engine, body: dict[str, Any]) -> dict[str, Any]:
    """Store a new recipe version and make it the current recipe."""
    with engine.begin() as conn:
        version = _next_version(conn, recipes.c.version)
        previous = conn.execute(
            select(recipes.c.body).order_by(recipes.c.version.desc())
        ).first()
        conn.execute(
            insert(recipes).values(
                version=version,
                body=body["recipe"],
                reason=body["reason"],
                proposed_by=body["handler_id"],
                approved_by=body["handler_id"],
                created_at=now(),
            )
        )
        conn.execute(update(settings).values(recipe_version=version))
    diff = _diff("" if previous is None else previous.body, body["recipe"])
    return {"version": version, "diff": diff}


def add_cost(engine: Engine, round_id: str, cost: float) -> dict[str, Any]:
    """Add to what the round has spent."""
    with engine.begin() as conn:
        row = _open_for_write(conn, round_id)
        conn.execute(
            update(rounds)
            .where(rounds.c.round_id == round_id)
            .values(cost=float(row.cost) + cost)
        )
    return get_round(engine, round_id)


def record_verdict(
    engine: Engine, round_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """Keep or roll back from the round's own floors, not the settings now."""
    with engine.begin() as conn:
        row = _open_for_write(conn, round_id)
        new = _scores(body, "after", body["grade_missing"])
        old = _scores(body, "before", False)
        kept, why = keep_or_roll_back(
            new, old, _floors(row), _noise(row), _tolerance(row)
        )
        conn.execute(
            update(rounds)
            .where(rounds.c.round_id == round_id)
            .values(
                tried_version=body["version"],
                kept=kept,
                why=why,
                stage="The verdict",
                before_accuracy=old["accuracy"],
                before_grade=old["grade"],
                before_cost=old["cost_per_claim"],
                before_time=old["seconds_per_claim"],
                after_accuracy=new["accuracy"],
                after_grade=None if body["grade_missing"] else new["grade"],
                after_cost=new["cost_per_claim"],
                after_time=new["seconds_per_claim"],
            )
        )
        if kept:
            conn.execute(update(settings).values(configuration_version=body["version"]))
    return get_round(engine, round_id)


def start_claim(engine: Engine, run_id: str, claim_id: str) -> dict[str, str]:
    """Let one claim start, or stop the evaluation once the limit is spent."""
    over = False
    with engine.begin() as conn:
        link = conn.execute(
            select(round_runs).where(round_runs.c.run_id == run_id)
        ).first()
        if link is None:
            return {"claim_id": claim_id}
        row = _require(conn, link.round_id)
        over = float(row.cost) >= float(row.spending_limit)
        if over:
            conn.execute(
                update(runs)
                .where(runs.c.run_id == run_id)
                .values(status="stopped", finished_at=now())
            )
            if row.kept is None:
                conn.execute(
                    update(rounds)
                    .where(rounds.c.round_id == link.round_id)
                    .values(kept=False, why=LIMIT_WHY, stage="The verdict")
                )
    if over:
        raise StoreError(409, LIMIT_WHY)
    return {"claim_id": claim_id}


def afford(engine: Engine, round_id: str, model: str, set_name: str, scope: str) -> str:
    """The refusal sentence when the estimate is more than the round has left."""
    with engine.connect() as conn:
        row = _require(conn, round_id)
    count = _set_size(engine, set_name, scope)
    estimate = count * _highest_cost(engine, model)
    left = float(row.spending_limit) - float(row.cost)
    if estimate > left:
        return (
            f"Refused: the evaluation could cost about ${estimate:.2f} "
            f"and ${left:.2f} of the spending limit is left."
        )
    return ""


def link_run(engine: Engine, round_id: str, run: dict[str, Any]) -> None:
    """Remember which round an evaluation belongs to."""
    with engine.begin() as conn:
        conn.execute(
            insert(round_runs).values(
                run_id=run["run_id"],
                round_id=round_id,
                set_name=run["set_name"],
                scope=run["scope"],
                configuration_version=run["version"],
                counts=run["scope"] == "all",
            )
        )


def capture(engine: Engine, run_id: str) -> None:
    """Copy a finished evaluation's measures onto its round, when it has one."""
    from backend.runs import get_evaluation  # noqa: PLC0415

    with engine.connect() as conn:
        link = conn.execute(
            select(round_runs.c.run_id).where(round_runs.c.run_id == run_id)
        ).first()
    if link is None:
        return
    scored = get_evaluation(engine, run_id)
    with engine.begin() as conn:
        conn.execute(
            update(round_runs)
            .where(round_runs.c.run_id == run_id)
            .values(
                accuracy=scored["accuracy"],
                grade=scored["grade"],
                cost_per_claim=scored["model_cost_per_claim"],
                seconds_per_claim=scored["seconds_per_claim"],
            )
        )


def version_scores(engine: Engine) -> dict[int, dict[str, Any]]:
    """Average the whole-set held-out runs a round recorded for each version."""
    with engine.connect() as conn:
        rows = conn.execute(
            select(round_runs).where(
                round_runs.c.counts.is_(True),
                round_runs.c.set_name == "held_out",
                round_runs.c.accuracy.is_not(None),
            )
        ).all()
    grouped: dict[int, list[Any]] = {}
    for row in rows:
        grouped.setdefault(int(row.configuration_version), []).append(row)
    return {version: _average(found) for version, found in grouped.items()}


def list_rounds(engine: Engine) -> dict[str, Any]:
    """Newest first, with a point for each version a round has scored."""
    with engine.connect() as conn:
        rows = conn.execute(select(rounds).order_by(rounds.c.id.desc())).all()
        recipe_rows = conn.execute(select(recipes).order_by(recipes.c.version)).all()
    scores = version_scores(engine)
    chart = [
        {"version": version, "accuracy": score["accuracy"], "grade": score["grade"]}
        for version, score in sorted(scores.items())
    ]
    return {
        "rounds": [_round(engine, row) for row in rows],
        "chart": chart,
        "recipes": [
            _recipe(recipe_rows, index) for index, _row in enumerate(recipe_rows)
        ],
    }


def get_round(engine: Engine, round_id: str) -> dict[str, Any]:
    """One round, including a proposal's diff when one is waiting."""
    with engine.connect() as conn:
        row = _require(conn, round_id)
    return _round(engine, row)


def read_results(engine: Engine, round_id: str) -> dict[str, Any]:
    """What the improver may see. Held-out claims stay out of it."""
    with engine.connect() as conn:
        row = _require(conn, round_id)
        current = conn.execute(select(settings.c.configuration_version)).scalar_one()
        earlier = conn.execute(
            select(rounds).where(rounds.c.id < row.id).order_by(rounds.c.id)
        ).all()
    scores = version_scores(engine)
    queue = _set_average(engine, int(current), "queue")
    report = {
        "version": int(current),
        "queue": queue,
        "held_out": scores.get(int(current)),
        "queue_runs": _count(engine, int(current), "queue"),
        "held_out_runs": _count(engine, int(current), "held_out"),
        "claims": _queue_claims(engine, int(current)),
        "earlier_rounds": [_earlier(item) for item in earlier],
        "objectives": _floors(row),
        "noise": _noise(row),
        "tolerance": _tolerance(row),
        "rule": RULE,
        "spending_left": round(float(row.spending_limit) - float(row.cost), 4),
        "models_allowed": models_allowed(),
    }
    return report


def _queue_claims(engine: Engine, version: int) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        run_id = conn.execute(
            select(round_runs.c.run_id)
            .where(
                round_runs.c.counts.is_(True),
                round_runs.c.set_name == "queue",
                round_runs.c.configuration_version == version,
            )
            .order_by(round_runs.c.run_id.desc())
        ).scalar()
    if run_id is None:
        return []
    from backend.runs import get_evaluation  # noqa: PLC0415

    scored = get_evaluation(engine, str(run_id))
    wrong = [claim for claim in scored["claims"] if claim["miss"]]
    right = [claim for claim in scored["claims"] if not claim["miss"]]
    ranked = sorted(right, key=lambda claim: _grade_of(engine, str(run_id), claim))
    chosen = wrong + ranked[:5]
    return [_shown(engine, str(run_id), claim) for claim in chosen]


def _shown(engine: Engine, run_id: str, claim: dict[str, Any]) -> dict[str, Any]:
    with engine.connect() as conn:
        decision = conn.execute(
            select(handler_decisions).where(
                handler_decisions.c.set_name == "queue",
                handler_decisions.c.claim_id == claim["source_claim_id"],
            )
        ).one()
        explanation = conn.execute(
            select(
                grades.c.score,
                grades.c.letter,
                grades.c.same_grounds,
                grades.c.same_section,
            ).where(grades.c.run_id == run_id, grades.c.claim_id == claim["claim_id"])
        ).first()
    with engine.connect() as conn:
        note = conn.execute(
            select(decisions.c.explanation).where(
                decisions.c.claim_id == claim["claim_id"]
            )
        ).scalar()
    grade = (
        None
        if explanation is None
        else {
            "score": explanation.score,
            "letter": explanation.letter,
            "same_grounds": explanation.same_grounds,
            "same_section": explanation.same_section,
        }
    )
    return {
        "claim_id": claim["source_claim_id"],
        "handler_outcome": decision.outcome,
        "handler_payout": decision.payout,
        "reason": decision.reason,
        "reference": decision.reference,
        "outcome": claim["outcome"],
        "payout": claim["payout"],
        "rationale": note or "",
        "grade": grade,
    }


def _grade_of(engine: Engine, run_id: str, claim: dict[str, Any]) -> float:
    with engine.connect() as conn:
        score = conn.execute(
            select(grades.c.score).where(
                grades.c.run_id == run_id, grades.c.claim_id == claim["claim_id"]
            )
        ).scalar()
    if score is None:
        return 99.0
    return float(score)


def _count(engine: Engine, version: int, set_name: str) -> int:
    with engine.connect() as conn:
        found = conn.execute(
            select(func.count())
            .select_from(round_runs)
            .where(
                round_runs.c.counts.is_(True),
                round_runs.c.set_name == set_name,
                round_runs.c.configuration_version == version,
                round_runs.c.accuracy.is_not(None),
            )
        ).scalar_one()
    return int(found)


def _set_average(engine: Engine, version: int, set_name: str) -> dict[str, Any] | None:
    with engine.connect() as conn:
        rows = conn.execute(
            select(round_runs).where(
                round_runs.c.counts.is_(True),
                round_runs.c.set_name == set_name,
                round_runs.c.configuration_version == version,
                round_runs.c.accuracy.is_not(None),
            )
        ).all()
    if not rows:
        return None
    return _average(rows)


def _average(rows: Sequence[Any]) -> dict[str, Any]:
    grades_found = [row.grade for row in rows if row.grade is not None]
    grade = None if not grades_found else sum(grades_found) / len(grades_found)
    count = len(rows)
    return {
        "accuracy": sum(row.accuracy for row in rows) / count,
        "grade": grade,
        "cost_per_claim": sum(row.cost_per_claim for row in rows) / count,
        "seconds_per_claim": sum(row.seconds_per_claim for row in rows) / count,
    }


def _highest_cost(engine: Engine, model: str) -> float:
    direct = _max_cost(engine, model)
    if direct is not None:
        return direct
    with engine.connect() as conn:
        current = conn.execute(select(settings.c.configuration_version)).scalar_one()
        current_model = conn.execute(
            select(configurations.c.model).where(configurations.c.version == current)
        ).scalar_one()
    base = _max_cost(engine, str(current_model))
    if base is None:
        return 0.0
    return base * _price_ratio(model, str(current_model))


def _max_cost(engine: Engine, model: str) -> float | None:
    with engine.connect() as conn:
        found = conn.execute(
            select(runs.c.run_id).where(
                runs.c.model == model, runs.c.status == "finished"
            )
        ).scalars()
        costs = []
        for run_id in found:
            claims = conn.execute(
                select(func.count())
                .select_from(run_claims)
                .where(run_claims.c.run_id == run_id)
            ).scalar_one()
            spent = conn.execute(
                select(func.sum(model_usage.c.cost)).where(
                    model_usage.c.run_id == run_id
                )
            ).scalar()
            if claims and spent:
                costs.append(float(spent) / int(claims))
    if not costs:
        return None
    return max(costs)


def _price_ratio(model: str, current: str) -> float:
    listed = {row["model"]: row for row in models_allowed()}
    target = listed.get(model)
    baseline = listed.get(current)
    if target is None or baseline is None:
        return 1.0
    ratios = []
    for key in ("input_per_million", "output_per_million"):
        old = float(baseline[key])
        if old:
            ratios.append(float(target[key]) / old)
    if not ratios:
        return 1.0
    return max(ratios)


def _set_size(engine: Engine, set_name: str, scope: str) -> int:
    from backend.runs import _sources  # noqa: PLC0415

    with engine.connect() as conn:
        return len(_sources(conn, set_name, scope))


def _round(engine: Engine, row: Any) -> dict[str, Any]:
    proposal = None
    if row.proposal_tool:
        proposal = {
            "tool": row.proposal_tool,
            "model": row.proposal_model,
            "reasoning_effort": row.proposal_reasoning,
            "reason": row.proposal_reason,
            "diff": _proposal_diff(engine, row),
        }
    verdict = ""
    if row.kept is True:
        verdict = "Kept"
    elif row.kept is False:
        verdict = "Rolled back"
    return {
        "round_id": row.round_id,
        "stage": row.stage,
        "done": row.done,
        "of": row.total,
        "status": row.status,
        "proposal": proposal,
        "before": _band(row, "before"),
        "after": _band(row, "after"),
        "verdict": verdict,
        "why": row.why,
        "cost": row.cost,
        "tried_version": row.tried_version,
        "decision": row.decision_name,
        "decision_reason": row.decision_reason,
    }


def _proposal_diff(engine: Engine, row: Any) -> str:
    if row.proposal_tool == "propose_recipe":
        with engine.connect() as conn:
            current = conn.execute(select(settings.c.recipe_version)).scalar_one()
            body = conn.execute(
                select(recipes.c.body).where(recipes.c.version == current)
            ).scalar_one()
        return _diff(body, row.proposal_recipe)
    with engine.connect() as conn:
        current = conn.execute(select(settings.c.configuration_version)).scalar_one()
        text = conn.execute(
            select(configurations.c.instructions).where(
                configurations.c.version == current
            )
        ).scalar_one()
    return _diff(text, row.proposal_instructions)


def _band(row: Any, side: str) -> dict[str, Any] | None:
    accuracy = getattr(row, f"{side}_accuracy")
    if accuracy is None:
        return None
    return {
        "accuracy": accuracy,
        "grade": getattr(row, f"{side}_grade"),
        "cost_per_claim": getattr(row, f"{side}_cost"),
        "seconds_per_claim": getattr(row, f"{side}_time"),
    }


def _earlier(row: Any) -> dict[str, Any]:
    return {
        "round_id": row.round_id,
        "verdict": "Kept" if row.kept else "Rolled back" if row.kept is False else "",
        "why": row.why,
        "cost": row.cost,
    }


def _recipe(rows: Sequence[Any], index: int) -> dict[str, Any]:
    row = rows[index]
    previous = "" if index == 0 else rows[index - 1].body
    return {
        "version": row.version,
        "reason": row.reason,
        "diff": _diff(previous, row.body),
    }


def _diff(before: str, after: str) -> str:
    if not before:
        return ""
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile="before",
            tofile="after",
        )
    )


def _scores(body: dict[str, Any], side: str, grade_missing: bool) -> dict[str, Any]:
    prefix = "" if side == "after" else "before_"
    grade = None if grade_missing and side == "after" else body[f"{prefix}grade"]
    return {
        "accuracy": body[f"{prefix}accuracy"],
        "grade": grade,
        "cost_per_claim": body[f"{prefix}cost_per_claim"],
        "seconds_per_claim": body[f"{prefix}seconds_per_claim"],
    }


def _floors(row: Any) -> dict[str, float]:
    return {"accuracy": row.accuracy_floor, "grade": row.grade_floor}


def _noise(row: Any) -> dict[str, float]:
    return {
        "accuracy": row.noise_accuracy,
        "grade": row.noise_grade,
        "cost_per_claim": row.noise_cost,
        "seconds_per_claim": row.noise_time,
    }


def _tolerance(row: Any) -> dict[str, float]:
    return {
        "accuracy": row.tolerance_accuracy,
        "grade": row.tolerance_grade,
        "cost_per_claim": row.tolerance_cost,
        "seconds_per_claim": row.tolerance_time,
    }


def _next_version(conn: Any, column: Any) -> int:
    current = conn.execute(select(func.max(column))).scalar()
    return int(current or 0) + 1


def _require(conn: Any, round_id: str) -> Any:
    row = conn.execute(select(rounds).where(rounds.c.round_id == round_id)).first()
    if row is None:
        raise StoreError(404, "No round with that id.")
    return row


def _open_for_write(conn: Any, round_id: str) -> Any:
    row = _require(conn, round_id)
    if row.status == "stopped":
        raise StoreError(409, STOPPED)
    return row
