"""Lambda serving: no seed on import, a null pool, and the built dashboard."""

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from backend.main import handler

HEALTH = {
    "version": "2.0",
    "routeKey": "$default",
    "rawPath": "/api/health",
    "rawQueryString": "",
    "headers": {"host": "test"},
    "requestContext": {
        "accountId": "123456789012",
        "apiId": "api",
        "domainName": "test",
        "domainPrefix": "test",
        "http": {
            "method": "GET",
            "path": "/api/health",
            "protocol": "HTTP/1.1",
            "sourceIp": "127.0.0.1",
            "userAgent": "test",
        },
        "requestId": "id",
        "routeKey": "$default",
        "stage": "$default",
        "time": "09/Dec/2026:00:00:00 +0000",
        "timeEpoch": 0,
    },
    "isBase64Encoded": False,
}


def _event(path: str) -> dict:
    event = {**HEALTH, "rawPath": path}
    event["requestContext"] = {
        **HEALTH["requestContext"],
        "http": {**HEALTH["requestContext"]["http"], "path": path},
    }
    return event


class _Context:
    function_name = "undercover"
    function_version = "1"
    invoked_function_arn = "arn:aws:lambda:us-east-1:123:function:undercover"
    memory_limit_in_mb = 128
    aws_request_id = "id"
    log_group_name = "group"
    log_stream_name = "stream"
    identity = None
    client_context = None

    def get_remaining_time_in_millis(self) -> int:
        return 1000


def test_handler_serves_health_and_a_built_dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv("UNDERCOVER_DASHBOARD", str(tmp_path))
    (tmp_path / "index.html").write_text("<p>queue</p>", encoding="utf-8")
    (tmp_path / "app.js").write_text("console.log(1)", encoding="utf-8")
    context: Any = _Context()
    health = handler(HEALTH, context)
    assert health["statusCode"] == 200
    assert "ok" in health["body"]
    page = handler(_event("/"), context)
    claim = handler(_event("/claims/CLM-1001"), context)
    script = handler(_event("/app.js"), context)
    assert "queue" in page["body"]
    assert "queue" in claim["body"]
    assert script["body"] == "console.log(1)"


def test_import_does_not_seed(tmp_path):
    database = tmp_path / "fresh.sqlite"
    root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{database}"
    env["PYTHONPATH"] = str(root)
    subprocess.run(
        [sys.executable, "-c", "import backend.main"],
        cwd=tmp_path,
        env=env,
        check=True,
    )
    assert not database.exists()


def test_dashboard_files_and_a_missing_api_path(client, tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("UNDERCOVER_DASHBOARD", str(empty))
    missing = client.get("/")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Not Found"}
    assert client.get("/api/health").json() == {"status": "ok"}

    built = tmp_path / "built"
    (built / "assets").mkdir(parents=True)
    (built / "index.html").write_text("<p>queue</p>", encoding="utf-8")
    (built / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    monkeypatch.setenv("UNDERCOVER_DASHBOARD", str(built))
    assert "queue" in client.get("/").text
    assert "queue" in client.get("/claims/CLM-1001").text
    assert client.get("/assets/app.js").text == "console.log(1)"
    unknown = client.get("/api/no-such-route")
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "Not Found"}
