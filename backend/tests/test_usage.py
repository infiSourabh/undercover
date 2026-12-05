from backend.usage import usage_total


def test_usage_missing_cost_is_rejected(client):
    response = client.post(
        "/api/claims/CLM-1001/usage",
        json={"run_id": "", "prompt_tokens": 1, "completion_tokens": 1},
    )
    assert response.status_code == 422
    spec = client.get("/openapi.json").json()
    operation = spec["paths"]["/api/claims/{claim_id}/usage"]["post"]
    assert operation["operationId"] == "record_usage"
    assert operation["requestBody"]["required"] is True
    time_operation = spec["paths"]["/api/claims/{claim_id}/time"]["post"]
    assert time_operation["operationId"] == "record_time"
    assert time_operation["requestBody"]["required"] is True


def test_usage_totals_stay_on_their_run(client, engine):
    body = {"prompt_tokens": 10, "completion_tokens": 4, "cost": 0.02}
    client.post("/api/claims/CLM-1001/usage", json={"run_id": "run-1", **body})
    client.post("/api/claims/CLM-1001/usage", json={"run_id": "", **body})
    assert usage_total(engine, "run-1") == 0.02
    assert usage_total(engine, "") == 0.02
