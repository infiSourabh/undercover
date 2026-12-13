"""The claim text the security check and get_claim both give the model."""

from __future__ import annotations

import json
from typing import Any

_FIELDS = (
    "summary",
    "story",
    "items",
    "documents",
    "incident_date",
    "incident_location",
    "amount_claimed",
    "claim_type",
)


def claim_text(claim: dict[str, Any]) -> str:
    """The customer's words, as the claim agent reads the claim."""
    body = {field: claim[field] for field in _FIELDS}
    body["policy"] = claim["policy"]
    body["previous_claims"] = claim["previous_claims"]
    return json.dumps(body, indent=2)
