from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from backend.db import company
from backend.main import create_app


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'undercover.sqlite'}"


@pytest.fixture
def app(db_url: str):
    return create_app(db_url)


@pytest.fixture
def engine(app):
    return app.state.engine


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture
def set_limit(engine):
    def set_(limit: float) -> None:
        with engine.begin() as conn:
            conn.execute(update(company).values(payout_approval_limit=limit))

    return set_


@pytest.fixture(autouse=True)
def no_agent(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:9")
