import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import update

from backend.db import is_seeded, seed, settings
from backend.main import create_app

DANA = "dana.whitfield@undercover.example"
MARCUS = "marcus.oyelaran@undercover.example"


def _mint(private_key, email: str) -> str:
    return jwt.encode(
        {
            "email": email,
            "aud": "authenticated",
            "sub": email,
            "exp": int(time.time()) + 3600,
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "test-key"},
    )


@pytest.fixture(scope="session")
def signing():
    """A local stand-in that publishes the public key the backend checks."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": "test-key", "alg": "RS256", "use": "sig"})
    body = json.dumps({"keys": [jwk]}).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    yield {"url": url, "private": private_key}
    server.shutdown()


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'undercover.sqlite'}"


@pytest.fixture
def app(db_url: str, signing, monkeypatch):
    monkeypatch.setenv("VITE_SUPABASE_URL", signing["url"])
    application = create_app(db_url)
    if not is_seeded(application.state.engine):
        seed(application.state.engine)
    return application


@pytest.fixture
def engine(app):
    return app.state.engine


@pytest.fixture
def token_for(signing):
    """A signed access token for an email address."""

    def make(email: str) -> str:
        return _mint(signing["private"], email)

    return make


@pytest.fixture(autouse=True)
def undercover_api_key(monkeypatch) -> str:
    """The key the agent's calls send. One test removes it."""
    key = secrets.token_urlsafe(32)
    monkeypatch.setenv("UNDERCOVER_API_KEY", key)
    return key


@pytest.fixture
def client(app, token_for, undercover_api_key) -> TestClient:
    return TestClient(
        app,
        headers={
            "Authorization": f"Bearer {token_for(DANA)}",
            "X-API-Key": undercover_api_key,
        },
    )


@pytest.fixture
def handler(app, token_for) -> TestClient:
    """Dana signed in, without the agent's key."""
    return TestClient(app, headers={"Authorization": f"Bearer {token_for(DANA)}"})


@pytest.fixture
def marcus(app, token_for) -> TestClient:
    """Marcus signed in, without the agent's key."""
    return TestClient(app, headers={"Authorization": f"Bearer {token_for(MARCUS)}"})


@pytest.fixture
def anon(app) -> TestClient:
    return TestClient(app)


@pytest.fixture
def set_limit(engine):
    def set_(limit: float) -> None:
        with engine.begin() as conn:
            conn.execute(update(settings).values(approval_limit=limit))

    return set_


@pytest.fixture(autouse=True)
def no_agent(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:9")
    monkeypatch.setenv("UNDERCOVER_AGENT_RUNTIME", "")
    monkeypatch.setenv("UNDERCOVER_COPILOT", "http://127.0.0.1:9")
    monkeypatch.setenv("UNDERCOVER_COPILOT_RUNTIME", "")

    def accepted(*args, **kwargs):
        return {"accepted": True}

    monkeypatch.setattr("backend.copilot_service.send", accepted)
    for key in list(os.environ):
        if key.startswith("AGENTCORE_CREDENTIAL_") and key.endswith("_NAME"):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def no_judge(monkeypatch):
    monkeypatch.setattr("backend.runs.grade", lambda server, state: None)
