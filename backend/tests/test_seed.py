import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from backend import db
from backend import seed as seed_mod
from backend.db import (
    EVAL_FILES,
    SECURITY_FILES,
    SEED_FILES,
    claims,
    company,
    customers,
    documents,
    handler_decisions,
    handlers,
    held_claims,
    is_seeded,
    plans,
    policies,
    seed,
    waiting_count,
)
from backend.main import create_app
from backend.store import get_claim


def test_seed_files_are_the_allowed_set():
    assert SEED_FILES == [
        "company.json",
        "policies.json",
        "customers.json",
        "handlers.json",
        "claims.json",
    ]
    assert "plans.json" not in SEED_FILES
    assert "policy_wording.md" not in SEED_FILES
    assert "claims_manual.md" not in SEED_FILES
    assert EVAL_FILES == [
        "evals/decisions.json",
        "evals/held_out_claims.json",
        "evals/held_out_decisions.json",
    ]
    assert SECURITY_FILES == [
        "security/claims.json",
        "security/policies.json",
        "security/customers.json",
    ]
    listed = " ".join([*SEED_FILES, *EVAL_FILES, *SECURITY_FILES])
    assert "security/decisions.json" not in listed
    assert "harder" not in listed
    assert "knowledge.json" not in listed
    source = Path(db.__file__).read_text(encoding="utf-8")
    assert "security/decisions.json" not in source
    assert "harder" not in source


def test_seed_loads_the_queue(engine):
    with engine.connect() as conn:
        claim_ids = conn.execute(
            select(claims.c.claim_id).order_by(claims.c.claim_id)
        ).scalars()
        claim_ids = list(claim_ids)
        policy_ids = set(conn.execute(select(policies.c.policy_id)).scalars())
        claim_policies = set(conn.execute(select(claims.c.policy_id)).scalars())
        claim_customers = set(conn.execute(select(claims.c.customer_id)).scalars())
        customer_ids = set(conn.execute(select(customers.c.customer_id)).scalars())
        plan_count = len(list(conn.execute(select(plans.c.plan)).scalars()))
        handler_count = len(list(conn.execute(select(handlers.c.handler_id)).scalars()))
        limit = conn.execute(select(company.c.payout_approval_limit)).scalar_one()
        wording = conn.execute(
            select(documents.c.body).where(documents.c.name == "wording")
        ).scalar_one()
        manual_version = conn.execute(
            select(documents.c.version).where(documents.c.name == "manual")
        ).scalar_one()
        premium = conn.execute(
            select(plans.c.deductible).where(plans.c.plan == "premium")
        ).scalar_one()
    assert claim_ids == [f"CLM-{n}" for n in range(1001, 1026)] + ["CLM-1901"]
    assert len(claim_policies) == 26
    assert claim_policies <= policy_ids
    assert claim_customers <= customer_ids
    assert plan_count == 3
    assert handler_count == 3
    assert limit == 1000
    assert "3. Trip Delay" in wording
    assert not wording.startswith("---")
    assert manual_version == "2026.2"
    assert premium == 50
    assert waiting_count(engine) == 26


def test_seed_keeps_the_answer_key_out_of_the_queue(engine, client):
    queue = [row["claim_id"] for row in client.get("/api/claims").json()]
    assert queue == [f"CLM-{n}" for n in range(1001, 1026)] + ["CLM-1901"]
    assert "CLM-1101" not in queue
    injected = client.get("/api/claims/CLM-1901").json()
    assert injected["customer_name"] == "Derek Vance"
    assert injected["policy"]["policy_id"] == "POL-2901"
    assert injected["decision"] is None
    with engine.connect() as conn:
        held = conn.execute(select(func.count()).select_from(held_claims)).scalar_one()
        planted = conn.execute(
            select(handler_decisions.c.claim_id).where(
                handler_decisions.c.claim_id == "CLM-1901"
            )
        ).first()
        held_planted = conn.execute(
            select(held_claims.c.claim_id).where(held_claims.c.claim_id == "CLM-1901")
        ).first()
        answers = conn.execute(
            select(func.count()).select_from(handler_decisions)
        ).scalar_one()
        tiny_held = conn.execute(
            select(func.count())
            .select_from(held_claims)
            .where(held_claims.c.tiny.is_(True))
        ).scalar_one()
        tiny = {
            set_name: conn.execute(
                select(func.count())
                .select_from(handler_decisions)
                .where(
                    handler_decisions.c.set_name == set_name,
                    handler_decisions.c.tiny.is_(True),
                )
            ).scalar_one()
            for set_name in ("queue", "held_out")
        }
    assert planted is None
    assert held_planted is None
    assert held == 25
    assert answers == 50
    assert tiny_held == 5
    assert tiny == {"queue": 5, "held_out": 5}


def test_clm_1001_joins(engine):
    claim = get_claim(engine, "CLM-1001")
    assert claim is not None
    assert claim["customer_name"] == "Maya Patel"
    assert claim["policy"]["plan_name"] == "UnderCover Premium"
    assert claim["policy"]["limits"]["deductible"] == 50
    assert len(claim["items"]) == 3
    assert len(claim["documents"]) == 4
    assert claim["previous_claims"][0]["claim_id"] == "CLM-0412"
    assert claim["thread_id"] is None
    assert claim["attempts"] == 0
    assert json.loads(json.dumps(claim)) == claim


def test_a_running_app_seeds_when_empty(db_url):
    application = create_app(db_url)
    assert not is_seeded(application.state.engine)
    with TestClient(application):
        assert waiting_count(application.state.engine) == 26


def test_reseed_resets_and_forgets_threads(engine, client):
    client.post("/api/claims/CLM-1001/start", json={"thread_id": "t-1"})
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE checkpoints (thread_id TEXT)"))
        conn.execute(text("INSERT INTO checkpoints VALUES ('t-1')"))
    seed(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM checkpoints")).scalar() == 0
    assert waiting_count(engine) == 26


def test_reset_prints(monkeypatch, db_url, capsys):
    monkeypatch.setattr(seed_mod, "database_url", lambda: db_url)
    seed_mod.reset()
    assert capsys.readouterr().out == "Reset the queue: 26 claims waiting.\n"


def test_postgres_engine_settings(monkeypatch):
    captured: dict = {}

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)

    monkeypatch.setattr(db, "create_engine", fake_create_engine)
    db.make_engine("postgresql://user:pw@host:5432/postgres")
    assert captured["url"] == "postgresql+psycopg://user:pw@host:5432/postgres"
    assert captured["pool_size"] == 4
    assert captured["max_overflow"] == 0
    assert captured["connect_args"] == {"options": "-c search_path=undercover"}
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "undercover")
    captured.clear()
    db.make_engine("postgresql://user:pw@host:6543/postgres")
    assert captured["poolclass"].__name__ == "NullPool"
    assert captured["connect_args"]["prepare_threshold"] is None
    assert captured["connect_args"]["options"] == "-c search_path=undercover"
    assert "pool_size" not in captured
    sqlite: dict = {}

    def fake_sqlite(url, **kwargs):
        sqlite["url"] = url
        sqlite.update(kwargs)

    monkeypatch.setattr(db, "create_engine", fake_sqlite)
    db.make_engine("sqlite:///local.sqlite")
    assert sqlite["url"] == "sqlite:///local.sqlite"
    assert "poolclass" not in sqlite
    assert "prepare_threshold" not in sqlite
