from backend.payout import Line, work_out_payout


def _line(description: str, amount: float, kind: str = "item", **extra) -> dict:
    line = {
        "description": description,
        "amount": amount,
        "quantity": 1,
        "kind": kind,
        "nights": 0,
        "hours": 0,
    }
    line.update(extra)
    return line


CLM_1002_LINES = [
    _line("Hard-shell suitcase", 280),
    _line("Wool suit", 420),
    _line("Dress shoes, one pair", 160),
    _line("Running shoes, one pair", 110),
    _line("Toiletry kit", 60),
    _line("Four shirts", 120, quantity=4),
]

CLM_1011_LINES = [
    _line("Hard-shell suitcase", 260),
    _line("Dinner jacket, black", 290),
    _line("Mirrorless camera body", 280, "electronics"),
    _line("Black oxford dress shoes", 230),
    _line("Four dress shirts", 340, quantity=4),
    _line("Dress trousers, black", 190),
    _line("Silver cufflinks", 120),
    _line("35mm lens", 240, "electronics"),
]


def _payout(client, policy_id: str, benefit: str, lines: list[dict], paid=0.0):
    return client.post(
        "/api/payouts",
        json={
            "policy_id": policy_id,
            "benefit": benefit,
            "lines": lines,
            "paid_by_others": paid,
        },
    )


def test_payout_for_clm_1002(client):
    response = _payout(client, "POL-2002", "baggage", CLM_1002_LINES)
    assert response.status_code == 200
    body = response.json()
    assert body["payout"] == 980.00
    assert body["needs_sign_off"] is False
    assert {"step": "Wool suit, limited to $300.00", "amount": 300.0} in body[
        "calculation"
    ]
    assert {"step": "Less the deductible", "amount": -50.0} in body["calculation"]


def test_payout_for_clm_1011_needs_sign_off(client):
    body = _payout(client, "POL-2011", "baggage", CLM_1011_LINES).json()
    assert body["payout"] == 1500.00
    assert (
        body["calculation"][-1]["step"] == "Less the amount over the maximum of $1,500"
    )
    assert body["needs_sign_off"] is True


def test_limit_comes_from_company(client, set_limit):
    set_limit(2000)
    body = _payout(client, "POL-2011", "baggage", CLM_1011_LINES).json()
    assert body["needs_sign_off"] is False


def test_unknown_policy_and_missing_field(client):
    assert _payout(client, "POL-9999", "baggage", CLM_1002_LINES).status_code == 404
    line = _line("Hat", 20)
    del line["quantity"]
    assert _payout(client, "POL-2002", "baggage", [line]).status_code == 422


def test_payout_route_is_required(client):
    operation = client.get("/openapi.json").json()["paths"]["/api/payouts"]["post"]
    assert operation["operationId"] == "calculate_payout"
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    assert set(schemas["PayoutBody"]["required"]) == {
        "policy_id",
        "benefit",
        "lines",
        "paid_by_others",
    }
    assert set(schemas["Line"]["required"]) == {
        "description",
        "amount",
        "quantity",
        "kind",
        "nights",
        "hours",
    }


POLICY = {
    "add_ons": [],
    "travelers": [{"name": "A"}, {"name": "B"}, {"name": "C"}],
    "trip": {"trip_cost": 1200.0},
    "limits": {
        "per_item_limit": 300.0,
        "trip_cancellation_max": 5000.0,
        "trip_delay_max": 1000.0,
        "baggage_max": 1500.0,
        "deductible": 50.0,
        "deductible_applies_to": ["baggage", "emergency_medical"],
    },
}


def _lines(*lines: dict) -> list[Line]:
    return [Line(**line) for line in lines]


def test_cash_is_capped_at_100():
    result = work_out_payout(
        POLICY,
        1000,
        "baggage",
        _lines(_line("Cash", 80, "cash"), _line("Cash", 70, "cash")),
        0,
    )
    assert {"step": "Cash, up to $100 in all", "amount": 100.0} in result["calculation"]
    assert result["payout"] == 50.0


def test_hotel_is_capped_per_room_per_night():
    result = work_out_payout(
        POLICY, 1000, "trip_delay", _lines(_line("Hotel", 2000, "hotel", nights=1)), 0
    )
    assert result["calculation"][0] == {
        "step": "Hotel, limited to $700.00",
        "amount": 700.0,
    }
    assert result["payout"] == 700.0


def test_meals_without_receipts_per_traveler_per_day():
    result = work_out_payout(
        POLICY,
        1000,
        "trip_delay",
        _lines(_line("Meals", 500, "meals_without_receipts", hours=30)),
        0,
    )
    assert result["payout"] == 210.0


def test_trip_cancellation_capped_at_trip_cost():
    result = work_out_payout(
        POLICY,
        1000,
        "trip_cancellation",
        _lines(_line("Prepaid tour", 1500, "expense")),
        100,
    )
    assert {"step": "Less what others have paid or refunded", "amount": -100.0} in (
        result["calculation"]
    )
    assert result["calculation"][-1]["step"] == (
        "Less the amount over the maximum of $1,200"
    )
    assert result["payout"] == 1200.0
    assert result["needs_sign_off"] is True


def test_nothing_left_to_pay():
    result = work_out_payout(
        POLICY, 1000, "trip_delay", _lines(_line("Taxi", 40, "expense")), 60
    )
    assert result["payout"] == 0.0
    assert result["calculation"][-1]["step"] == "Nothing is left to pay"


def test_electronics_plus_limit():
    policy = {
        **POLICY,
        "add_ons": [{"add_on": "electronics_plus", "electronics_per_item_limit": 1500}],
    }
    result = work_out_payout(
        policy, 1000, "baggage", _lines(_line("Laptop", 1200, "electronics")), 0
    )
    assert result["payout"] == 1150.0
