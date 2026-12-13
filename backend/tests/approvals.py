"""How the backend tests record an approval."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

MAKER = "UnderCover Agent, configuration 1"


def with_maker(body: dict[str, Any]) -> dict[str, Any]:
    """The decision body with who made it."""
    return {**body, "decided_by": body.get("decided_by") or MAKER}


def store_calculation(client: TestClient, claim_id: str, payout: float) -> None:
    """Store one medical expense, plus that plan's deductible."""
    claim = client.get(f"/api/claims/{claim_id}").json()
    deductible = float(claim["policy"]["limits"]["deductible"])
    stored = client.post(
        "/api/payouts",
        json={
            "claim_id": claim_id,
            "policy_id": claim["policy_id"],
            "benefit": "emergency_medical",
            "lines": [
                {
                    "description": "Emergency care",
                    "amount": payout + deductible,
                    "quantity": 1,
                    "kind": "expense",
                    "nights": 0,
                    "hours": 0,
                }
            ],
            "paid_by_others": 0,
        },
    )
    assert stored.status_code == 200, stored.text
    assert stored.json()["payout"] == payout


def approve(client: TestClient, claim_id: str, body: dict[str, Any]):
    """Record an approval after the calculation the payout rules would return."""
    store_calculation(client, claim_id, float(body["payout"]))
    return client.post(
        f"/api/claims/{claim_id}/decision",
        json=with_maker(body),
    )
