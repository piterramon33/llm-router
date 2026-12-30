import json
from pathlib import Path

import pytest

from llm_router.classifier import DifficultyModel, fit, leave_one_out
from llm_router.clients.base import Completion
from llm_router.clients.fake import FakeClient
from llm_router.config import load_profile
from llm_router.golden import load_split, select
from llm_router.judge import LLMJudge
from llm_router.ledger import Budget, Gateway
from llm_router.policies import Always, Cascade, Classifier, Context, Heuristic, build_policies
from llm_router.prompts import load_handbook
from llm_router.runner import run_evaluation
from llm_router.store import Store

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def setup(items, ledger):
    profile = load_profile("fake", ROOT / "config" / "models.toml")
    gateway = Gateway(FakeClient(items), ledger, Budget(100.0), "test")
    ctx = Context(gateway, profile, load_handbook(ROOT / "data" / "handbook.md"))
    judge_tier = profile.tiers["judge"]
    return ctx, LLMJudge(gateway, judge_tier.model, judge_tier.effort)


def _item(items, item_id):
    return next(i for i in items if i.id == item_id)


def test_reference_policies_use_one_tier(items, setup):
    ctx, _ = setup
    decision = Always("strong").route(_item(items, "lk-01"), ctx)
    assert decision.answered_by == "strong" and len(decision.calls) == 1
    assert decision.calls[0].model == "fake-strong"


def test_heuristic_sends_arithmetic_to_strong_and_lookups_to_cheap(items, setup):
    ctx, _ = setup
    policy = Heuristic.from_file(ROOT / "config" / "policies" / "heuristic.toml")
    assert policy.route(_item(items, "ms-03"), ctx).answered_by == "strong"
    assert policy.route(_item(items, "lk-03"), ctx).answered_by == "cheap"


def test_heuristic_rejects_unknown_rules():
    policy = Heuristic({"threshold": 1, "weights": {"made_up": 1}})
    with pytest.raises(ValueError):
        policy.score("How much?")


def test_cascade_costs_include_the_self_check(items, setup):
    ctx, _ = setup
    decision = Cascade().route(_item(items, "lk-01"), ctx)
    purposes = [call.purpose for call in decision.calls]
    assert purposes[:2] == ["answer", "self_check"]
    assert decision.cost_usd == pytest.approx(sum(c.cost_usd for c in decision.calls))
    assert decision.latency_ms == pytest.approx(sum(c.latency_ms for c in decision.calls))


def test_cascade_escalates_when_the_draft_fails(items, setup, monkeypatch):
    ctx, _ = setup
    original = ctx.gateway.client.complete

    def refuse_cheap(request):
        if request.model == "fake-cheap" and request.purpose == "answer":
            return Completion(text="", status="refused", model=request.model)
        return original(request)

    monkeypatch.setattr(ctx.gateway.client, "complete", refuse_cheap)
    decision = Cascade().route(_item(items, "lk-02"), ctx)
    assert decision.route == "cheap>strong"
    assert [c.purpose for c in decision.calls] == ["answer", "answer"]


def test_cascade_escalates_when_the_check_is_unparseable(items, setup, monkeypatch):
    ctx, _ = setup
    original = ctx.gateway.client.complete

    def broken_check(request):
        if request.purpose == "self_check":
            return Completion(text="not json", status="ok", model=request.model)
        return original(request)

    monkeypatch.setattr(ctx.gateway.client, "complete", broken_check)
    assert Cascade().route(_item(items, "lk-04"), ctx).route == "cheap>strong"
    assert Cascade({"on_check_failure": "keep"}).route(_item(items, "lk-05"), ctx).route == "cheap"


def test_shared_answers_are_paid_once(items, setup):
    ctx, _ = setup
    item = _item(items, "rs-07")
    Always("cheap").route(item, ctx)
    made = ctx.gateway.calls_made
    decision = Cascade().route(item, ctx)
    assert decision.calls[0].cached is True
    assert ctx.gateway.calls_made == made + 1 + (decision.route == "cheap>strong")
    # The reused call still reports what it cost when it was paid for.
    assert decision.calls[0].cost_usd > 0


def test_classifier_learns_and_leave_one_out_runs():
    questions = ["What is X?", "Who is Y?", "How much for 8 users and 3 add-ons over 12 days?",
                 "If we pay 2 invoices of $40 after 65 days, what is the fee?"] * 3
    labels = [0, 0, 1, 1] * 3
    model = fit(questions, labels, steps=400)
    assert model.probability(questions[2]) > model.probability(questions[0])
    assert len(leave_one_out(questions, labels, steps=100)) == len(questions)


def test_committed_classifier_was_trained_on_dev_only(items):
    model = DifficultyModel.load(ROOT / "config" / "policies" / "classifier.json")
    split = load_split(ROOT / "data" / "split.json")
    assert model.trained_on["split"] == "dev"
    assert model.trained_on["n"] <= len(select(items, split, "dev"))


def test_classifier_policy_routes_by_threshold(items, setup):
    ctx, _ = setup
    model = DifficultyModel.load(ROOT / "config" / "policies" / "classifier.json")
    model.threshold = 0.0
    assert Classifier(model).route(_item(items, "lk-01"), ctx).answered_by == "strong"
    model.threshold = 1.01
    assert Classifier(model).route(_item(items, "lk-01"), ctx).answered_by == "cheap"


def test_full_simulated_run_stores_every_row_and_resumes(items, ledger, tmp_path):
    profile = load_profile("fake", ROOT / "config" / "models.toml")
    store = Store(tmp_path / "runs.db")
    chosen = items[:12]
    policies = build_policies(["always-cheap", "always-strong", "cascade"],
                              ROOT / "config" / "policies")
    run_id = store.create_run(label="t", profile="fake", split="all", simulated=True,
                              git_sha=None, golden_hash="h", n_items=len(chosen), config={},
                              cap_usd=100.0)
    gateway = Gateway(FakeClient(items), ledger, Budget(100.0), run_id)
    ctx = Context(gateway, profile, load_handbook(ROOT / "data" / "handbook.md"))
    judge = LLMJudge(gateway, "fake-judge", "medium")
    outcome = run_evaluation(items=chosen, policies=policies, ctx=ctx, judge=judge,
                             store=store, run_id=run_id, workers=3)
    assert outcome["status"] == "done" and outcome["rows"] == 36
    overall = outcome["summary"]["overall"]
    assert overall["always-strong"]["cost_vs_strong"] == pytest.approx(1.0)
    assert overall["always-cheap"]["cost_total_usd"] < overall["always-strong"]["cost_total_usd"]
    assert overall["always-cheap"]["share_strong"] == 0.0
    # Resuming the same run makes no new calls.
    again = Gateway(FakeClient(items), ledger, Budget(100.0, ledger.spent(run_id)), run_id)
    ctx2 = Context(again, profile, load_handbook(ROOT / "data" / "handbook.md"))
    run_evaluation(items=chosen, policies=policies, ctx=ctx2,
                   judge=LLMJudge(again, "fake-judge", "medium"), store=store, run_id=run_id)
    assert again.calls_made == 0


def test_cap_stops_a_run_cleanly_and_keeps_rows(items, ledger, tmp_path):
    profile = load_profile("fake", ROOT / "config" / "models.toml")
    store = Store(tmp_path / "runs.db")
    run_id = store.create_run(label="t", profile="fake", split="all", simulated=True,
                              git_sha=None, golden_hash="h", n_items=10, config={}, cap_usd=0.02)
    gateway = Gateway(FakeClient(items), ledger, Budget(0.02), run_id)
    ctx = Context(gateway, profile, load_handbook(ROOT / "data" / "handbook.md"))
    outcome = run_evaluation(items=items[:10], policies=build_policies(
        ["always-strong"], ROOT / "config" / "policies"), ctx=ctx,
        judge=LLMJudge(gateway, "fake-judge", "medium"), store=store, run_id=run_id, workers=1)
    assert outcome["status"] == "capped"
    assert gateway.budget.spent_usd <= 0.02
    assert store.get_run(run_id)["status"] == "capped"


def test_judge_failure_is_not_a_grade(items, setup, monkeypatch):
    ctx, judge = setup
    monkeypatch.setattr(ctx.gateway.client, "complete",
                        lambda r: Completion(text="", status="refused", model=r.model))
    grade = judge.grade(_item(items, "lk-01"), "The Team plan costs $39 per month.")
    assert grade.status == "refused" and grade.score is None


def test_judge_parses_structured_verdicts(items, setup, monkeypatch):
    ctx, judge = setup
    monkeypatch.setattr(ctx.gateway.client, "complete", lambda r: Completion(
        text=json.dumps({"reason": "ok", "verdict": "partial"}), status="ok", model=r.model,
        usage={"input_tokens": 10, "output_tokens": 10}))
    grade = judge.grade(_item(items, "lk-02"), "14 days.")
    assert grade.verdict == "partial" and grade.score == 0.5 and grade.cost_usd > 0


def test_transient_errors_are_retried_on_resume(items, ledger, tmp_path):
    profile = load_profile("fake", ROOT / "config" / "models.toml")
    store = Store(tmp_path / "runs.db")
    chosen = items[:4]
    policies = build_policies(["always-cheap"], ROOT / "config" / "policies")
    run_id = store.create_run(label="t", profile="fake", split="all", simulated=True,
                              git_sha=None, golden_hash="h", n_items=4, config={}, cap_usd=100.0)

    class FlakyJudge(FakeClient):
        def complete(self, request):
            if request.purpose == "judge" and chosen[0].question not in request.user:
                return Completion(text="", status="error", model=request.model, error="429")
            return super().complete(request)

    def run_once(client):
        gateway = Gateway(client, ledger, Budget(100.0, ledger.spent(run_id)), run_id)
        ctx = Context(gateway, profile, load_handbook(ROOT / "data" / "handbook.md"))
        return run_evaluation(items=chosen, policies=policies, ctx=ctx,
                              judge=LLMJudge(gateway, "fake-judge", "medium"),
                              store=store, run_id=run_id, workers=1), gateway

    first, _ = run_once(FlakyJudge(items))
    failed = store.retryable_count(run_id)
    assert first["status"] == "partial" and failed == 3
    second, gateway = run_once(FakeClient(items))
    assert second["status"] == "done" and store.retryable_count(run_id) == 0
    # Only the failed judge calls were sent again; the answers came from the ledger.
    assert gateway.calls_made == failed
    assert all(r["score"] is not None for r in store.results(run_id))
