"""Grade a claim agent's rationale with Jev. This is the only module that calls it."""

from __future__ import annotations

import os
from typing import Any

from openrouter import OpenRouter
from openrouter.utils.retries import BackoffStrategy, RetryConfig

MODEL = "typesafe/jev-1.13"
TIMEOUT_MS = 10000
LETTERS = ("F", "C", "B", "A")
RUBRIC = {
    "F": (
        "different grounds from the handler's reason, "
        "or it contradicts the handler's reason"
    ),
    "C": (
        "partly the same as the handler's reason: one of the handler's grounds "
        "or the section is missing, or it adds a ground the handler did not give"
    ),
    "B": (
        "the same grounds and the same section of the policy wording "
        "as the handler's reason"
    ),
    "A": (
        "the same grounds and section as the handler's reason, and clearly better "
        "expressed: clearer for the customer, with the section and the figures, "
        "shorter, and no jargon"
    ),
}
QUESTIONS = {
    "grade": {
        "type": "score",
        "instructions": (
            "An expert claims handler decided a travel insurance claim and gave "
            "`handler.reason`, resting on `handler.reference`. Grade how well "
            "`agent.rationale` explains the same decision."
        ),
        "criteria": [f"{letter}: {text}" for letter, text in RUBRIC.items()],
    },
    "same_grounds": {
        "type": "noul",
        "instructions": (
            "`agent.rationale` gives the same main grounds for the decision "
            "as `handler.reason`"
        ),
    },
    "same_section": {
        "type": "noul",
        "instructions": (
            "`agent.rationale` refers to the same section of the policy wording "
            "as `handler.reference`"
        ),
    },
}


def origin() -> str:
    """The OpenRouter address, read once when the app is created."""
    return os.getenv("OPENROUTER_ORIGIN", "https://openrouter.ai")


def _retries() -> RetryConfig:
    return RetryConfig(
        strategy="none",
        backoff=BackoffStrategy(0, 0, 1, 0),
        retry_connection_errors=False,
    )


def call_judge(server: str, state: dict[str, Any]) -> Any:
    """Call Jev once, at this address, and do not retry."""
    client = OpenRouter(api_key=os.getenv("OPENROUTER_API_KEY"))
    return client.alpha.decisions.create(
        model=MODEL,
        state=state,
        questions=QUESTIONS,
        server_url=server,
        timeout_ms=TIMEOUT_MS,
        retries=_retries(),
    )


def grade(server: str, state: dict[str, Any]) -> dict[str, Any] | None:
    """The score, letter and two checks, or none when Jev cannot grade it."""
    try:
        return read_response(call_judge(server, state))
    except Exception:
        return None


def read_response(response: Any) -> dict[str, Any] | None:
    """The letter is the most likely grade, not a rounding of the score."""
    try:
        answers = response.answers
        probabilities = answers["grade"].probabilities
        if not probabilities:
            return None
        return {
            "score": float(answers["grade"].score),
            "letter": LETTERS[int(max(probabilities, key=probabilities.get))],
            "same_grounds": float(answers["same_grounds"].noul),
            "same_section": float(answers["same_section"].noul),
            "cost": float(response.usage.cost or 0),
        }
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return None
