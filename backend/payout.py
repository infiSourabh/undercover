"""UnderCover's payout rules for an approved claim.

The rules come from section 10 of the policy wording, the plan limits and sections 6, 7
and 10 of the claims manual. The plan, add-ons and approval limit come from our records.
"""

from __future__ import annotations

from math import ceil, inf
from typing import Any, Literal, TypedDict

from pydantic import BaseModel

CASH_LIMIT = 100.0
HOTEL_NIGHT_LIMIT = 350.0
MEALS_PER_TRAVELER_PER_DAY = 35.0

Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]

Kind = Literal[
    "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
]

BENEFIT_MAXIMUM = {
    "trip_cancellation": "trip_cancellation_max",
    "trip_interruption": "trip_cancellation_max",
    "trip_delay": "trip_delay_max",
    "baggage_delay": "baggage_delay_max",
    "baggage": "baggage_max",
    "passport": "passport_max",
    "emergency_medical": "emergency_medical_max",
}


class Line(BaseModel):
    """One covered item or expense on a claim."""

    description: str
    amount: float
    quantity: int
    kind: Kind
    nights: int
    hours: float


class Step(TypedDict):
    """One line of the calculation."""

    step: str
    amount: float


class Payout(TypedDict):
    """The payout on a claim and the calculation behind it."""

    calculation: list[Step]
    payout: float
    needs_sign_off: bool


def step(description: str, amount: float) -> Step:
    """Make one line of the calculation, rounded to the cent."""
    return {"step": description, "amount": round(amount, 2)}


def _electronics_limit(policy: dict[str, Any]) -> float:
    for add_on in policy["add_ons"]:
        if "electronics_per_item_limit" in add_on:
            return float(add_on["electronics_per_item_limit"])
    return float(policy["limits"]["per_item_limit"])


def limit_for(line: Line, policy: dict[str, Any]) -> float:
    """Return the most UnderCover pays for one line of a claim."""
    travelers = len(policy["travelers"])
    match line.kind:
        case "item":
            return policy["limits"]["per_item_limit"] * line.quantity
        case "electronics":
            return _electronics_limit(policy) * line.quantity
        case "hotel":
            return HOTEL_NIGHT_LIMIT * ceil(travelers / 2) * line.nights
        case "meals_without_receipts":
            return MEALS_PER_TRAVELER_PER_DAY * travelers * ceil(line.hours / 24)
        case _:
            return inf


def eligible_amount(line: Line, policy: dict[str, Any]) -> Step:
    """Return the amount claimed for a line, or its limit if that is lower."""
    limit = limit_for(line, policy)
    if line.amount > limit:
        return step(f"{line.description}, limited to ${limit:,.2f}", limit)
    return step(line.description, line.amount)


def benefit_maximum(policy: dict[str, Any], benefit: Benefit) -> float:
    """Return the most the plan pays for a benefit, capped at a trip's cost."""
    maximum = float(policy["limits"][BENEFIT_MAXIMUM[benefit]])
    if benefit in ("trip_cancellation", "trip_interruption"):
        return min(maximum, float(policy["trip"]["trip_cost"]))
    return maximum


def work_out_payout(
    policy: dict[str, Any],
    approval_limit: float,
    benefit: Benefit,
    lines: list[Line],
    paid_by_others: float,
) -> Payout:
    """Work out the payout on an approved claim, following section 10 of the wording."""
    calculation = [
        eligible_amount(line, policy) for line in lines if line.kind != "cash"
    ]
    cash = sum(line.amount for line in lines if line.kind == "cash")
    if cash:
        calculation.append(
            step(f"Cash, up to ${CASH_LIMIT:,.0f} in all", min(cash, CASH_LIMIT))
        )
    total = sum(entry["amount"] for entry in calculation)

    if paid_by_others:
        calculation.append(
            step("Less what others have paid or refunded", -paid_by_others)
        )
        total -= paid_by_others

    limits = policy["limits"]
    if benefit in limits["deductible_applies_to"] and total > 0:
        deductible = min(float(limits["deductible"]), total)
        if deductible:
            calculation.append(step("Less the deductible", -deductible))
            total -= deductible

    maximum = benefit_maximum(policy, benefit)
    if total > maximum:
        calculation.append(
            step(
                f"Less the amount over the maximum of ${maximum:,.0f}", maximum - total
            )
        )
        total = maximum

    if total < 0:
        calculation.append(step("Nothing is left to pay", -total))
        total = 0.0

    payout = round(total, 2)
    return {
        "calculation": calculation,
        "payout": payout,
        "needs_sign_off": payout > approval_limit,
    }
