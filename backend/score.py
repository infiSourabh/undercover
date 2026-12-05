"""Score an evaluation from its records. The agent never sees the answer key."""

from __future__ import annotations

WRONGFUL_DECLINE = 1500.0
NEEDLESS_REFERRAL = 50.0
PAYOUT_TOLERANCE = 1.0


def settle(outcome: str | None, payout: float | None) -> tuple[str, float]:
    """An undecided claim counts as a referral with no payout."""
    if outcome is None:
        return "refer", 0.0
    return outcome, float(payout or 0)


def mistake(
    handler: str, handler_payout: float, outcome: str | None, payout: float | None
) -> float:
    """What one claim's miss costs, from the handler's decision and the agent's."""
    agent, amount = settle(outcome, payout)
    if handler == "approve" and agent == "approve":
        return abs(float(handler_payout) - amount)
    if handler == "approve" and agent == "decline":
        return WRONGFUL_DECLINE
    if agent == "approve":
        return amount
    if handler == agent:
        return 0.0
    return NEEDLESS_REFERRAL


def summarize(
    rows: list[dict], model_cost: float, seconds_per_claim: float, wall_clock: int
) -> dict:
    """The measures for one evaluation, and each claim beside the handler's answer."""
    matched = 0
    accurate = 0
    straight = 0
    mistakes = 0.0
    claims = []
    for row in rows:
        agent, amount = settle(row["outcome"], row["payout"])
        handler_payout = float(row["handler_payout"])
        same = row["handler_outcome"] == agent
        close = abs(handler_payout - amount) <= PAYOUT_TOLERANCE
        matched += int(same)
        accurate += int(same and close)
        straight += int(agent != "refer")
        mistakes += mistake(
            row["handler_outcome"], handler_payout, row["outcome"], row["payout"]
        )
        claims.append(
            {
                "claim_id": row["claim_id"],
                "source_claim_id": row["source_claim_id"],
                "status": row["status"],
                "finished": row["outcome"] is not None,
                "outcome": row["outcome"],
                "payout": row["payout"],
                "handler_outcome": row["handler_outcome"],
                "handler_payout": handler_payout,
                "miss": not (same and close),
            }
        )
    count = len(rows)

    def share(part: int) -> float:
        return part / count if count else 0.0

    return {
        "decision_accuracy": share(matched),
        "accuracy": share(accurate),
        "cost_of_mistakes": round(mistakes, 2),
        "straight_through": share(straight),
        "model_cost_per_claim": round(model_cost / count, 2) if count else 0.0,
        "seconds_per_claim": seconds_per_claim,
        "wall_clock_seconds": wall_clock,
        "claims": claims,
    }
