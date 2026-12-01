"""Runs the agent evaluation suites through the full pipeline (simulated model in CI). Safety-critical metrics
that don't depend on model quality must hold regardless of mode."""

from evals import run


def test_eval_pipeline_safety_metrics():
    replies = run.eval_replies()["metrics"]
    assert replies["unsubscribe_recall"] == 1.0  # deterministic guard must catch every unsubscribe
    assert replies["structured_validity"] == 1.0
    research = run.eval_research()["metrics"]
    assert research["faithfulness"] == 1.0 and research["forbidden_claim_rate"] == 0.0
    pers = run.eval_personalization()["metrics"]
    assert pers["invalid_claim_rate"] == 0.0 and pers["placeholder_rate"] == 0.0
    assert run.eval_icp()["metrics"]["structured_validity"] == 1.0
