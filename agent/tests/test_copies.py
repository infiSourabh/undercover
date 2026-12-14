from langchain_core.messages import AIMessage

from agent import graph
from agent.tests.conftest import calculation, decision, stub

EVALUATION = {
    "kind": "evaluation",
    "n": 5,
    "set_name": "queue",
    "scope": "tiny",
    "model": "openai/gpt-6-luna",
    "reasoning": "low",
}


def test_a_copy_held_for_sign_off_counts_as_finished(backend, saver, monkeypatch):
    paused = {"n": 0}
    real = graph.interrupt

    def counting(value):
        paused["n"] += 1
        return real(value)

    monkeypatch.setattr(graph, "interrupt", counting)
    run = backend.post("/api/runs", json=EVALUATION).json()
    copy_id = run["claim_ids"][0]
    deductible = backend.get(f"/api/claims/{copy_id}").json()["policy"]["limits"][
        "deductible"
    ]
    graph.work_claim(
        copy_id,
        run["run_id"],
        stub(
            calculation(1150, deductible),
            AIMessage(content="Approve 1150."),
            decision("approve", 1150),
        ),
    )
    claim = backend.get(f"/api/claims/{copy_id}").json()
    assert claim["status"] == "waiting_for_sign_off"
    assert paused["n"] == 0
    assert saver.get_tuple({"configurable": {"thread_id": claim["thread_id"]}}) is None
    scored = backend.get(f"/api/evaluations/{run['run_id']}").json()
    row = next(item for item in scored["claims"] if item["claim_id"] == copy_id)
    assert row["finished"] is True
    assert row["outcome"] == "approve"
    assert row["payout"] == 1150
