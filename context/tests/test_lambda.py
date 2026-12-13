"""The context handler serves two calls in one process, as a Function URL would."""

import json

from context.server import handler

HOST = "context-lambda.lambda-url.us-east-1.on.aws"


def _event(body: dict, session: str | None = None) -> dict:
    headers = {
        "host": HOST,
        "content-type": "application/json",
        "accept": "application/json, text/event-stream",
    }
    if session:
        headers["mcp-session-id"] = session
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": "/mcp",
        "rawQueryString": "",
        "headers": headers,
        "requestContext": {
            "accountId": "123456789012",
            "apiId": "context",
            "domainName": HOST,
            "domainPrefix": "context",
            "http": {
                "method": "POST",
                "path": "/mcp",
                "protocol": "HTTP/1.1",
                "sourceIp": "127.0.0.1",
                "userAgent": "test",
            },
            "requestId": "id",
            "routeKey": "$default",
            "stage": "$default",
            "time": "13/Dec/2026:00:00:00 +0000",
            "timeEpoch": 0,
        },
        "body": json.dumps(body),
        "isBase64Encoded": False,
    }


def _post(body: dict, session: str | None = None) -> tuple[int, dict, str | None]:
    response = handler(_event(body, session), None)
    payload = json.loads(response.get("body") or "{}")
    headers = {key.lower(): value for key, value in response.get("headers", {}).items()}
    return response["statusCode"], payload, headers.get("mcp-session-id")


def test_two_function_url_calls_in_one_process():
    status, payload, session = _post(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0"},
            },
        }
    )
    assert status == 200, payload
    status, listed, _ = _post(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, session
    )
    assert status == 200, listed
    names = {tool["name"] for tool in listed["result"]["tools"]}
    assert "read_section" in names
    assert "lookup_term" in names
    status, called, _ = _post(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "read_section",
                "arguments": {"document": "claims_manual", "number": 14},
            },
        },
        session,
    )
    assert status == 200, called
    text = called["result"]["content"][0]["text"]
    assert "claims_manual.md" in text
    assert "14" in text
