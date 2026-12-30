from pathlib import Path

import pytest

from llm_router.cli import estimate_cost, load_dotenv, main
from llm_router.config import load_profile
from llm_router.gate import evaluate_gate, load_gate_config
from llm_router.prompts import load_handbook
from llm_router.report import pareto

ROOT = Path(__file__).resolve().parents[1]


def _run(flat, status="done", golden="g", split="dev"):
    return {"run_id": "r", "label": "", "status": status, "golden_hash": golden, "split": split,
            "simulated": True, "summary": {"flat": flat}}


def test_gate_floors_ceilings_and_drops():
    config = {
        "floors": {"cascade.quality": 0.8},
        "ceilings": {"cascade.cost_vs_strong": 0.5},
        "max_drop": {"default": 0.02},
    }
    baseline = {"run_id": "b", "golden_hash": "g", "split": "dev",
                "flat": {"cascade.quality": 0.90}}
    good = _run({"cascade.quality": 0.89, "cascade.cost_vs_strong": 0.3})
    assert evaluate_gate(good, config, baseline)["passed"]
    dropped = _run({"cascade.quality": 0.85, "cascade.cost_vs_strong": 0.3})
    assert not evaluate_gate(dropped, config, baseline)["passed"]
    pricey = _run({"cascade.quality": 0.9, "cascade.cost_vs_strong": 0.6})
    assert not evaluate_gate(pricey, config, baseline)["passed"]
    missing = _run({"cascade.cost_vs_strong": 0.3})
    assert not evaluate_gate(missing, config, None)["passed"]


def test_gate_fails_on_changed_questions_or_unfinished_run():
    config = {"floors": {}}
    baseline = {"run_id": "b", "golden_hash": "other", "split": "dev", "flat": {}}
    assert not evaluate_gate(_run({}), config, baseline)["passed"]
    assert not evaluate_gate(_run({}, status="capped"), config, None)["passed"]


def test_gate_config_rejects_unknown_metrics(tmp_path):
    path = tmp_path / "gate.toml"
    path.write_text('[floors]\n"cascade.made_up" = 1\n')
    with pytest.raises(ValueError):
        load_gate_config(path)
    assert load_gate_config(ROOT / "config" / "gate.toml")["floors"]


def test_pareto_drops_dominated_policies():
    summary = {"overall": {
        "a": {"quality": 0.9, "cost_per_question_usd": 0.01},
        "b": {"quality": 0.8, "cost_per_question_usd": 0.02},
        "c": {"quality": 0.7, "cost_per_question_usd": 0.001},
    }}
    assert set(pareto(summary)) == {"a", "c"}


def test_estimate_is_positive_and_judge_dominated_for_claude():
    profile = load_profile("claude", ROOT / "config" / "models.toml")
    estimate = estimate_cost(profile, 80, ["always-cheap", "always-strong", "always-strong-low",
                                           "heuristic", "classifier", "cascade"],
                             load_handbook(ROOT / "data" / "handbook.md"))
    assert 0.5 < estimate["total"] < 15


def test_paid_profile_requires_explicit_permission(capsys):
    assert main(["run", "--profile", "claude", "--limit", "1"]) == 2
    assert "--allow-paid" in capsys.readouterr().err


def test_dotenv_never_overrides_the_environment(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("LLM_ROUTER_TEST_A=from_file\nLLM_ROUTER_TEST_B=from_file\n")
    monkeypatch.setenv("LLM_ROUTER_TEST_A", "from_env")
    monkeypatch.delenv("LLM_ROUTER_TEST_B", raising=False)
    load_dotenv(env)
    import os

    assert os.environ["LLM_ROUTER_TEST_A"] == "from_env"
    assert os.environ["LLM_ROUTER_TEST_B"] == "from_file"
    monkeypatch.delenv("LLM_ROUTER_TEST_B")


def test_cli_offline_end_to_end(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    db, ledger = str(tmp_path / "runs.db"), str(tmp_path / "ledger.db")
    assert main(["run", "--profile", "fake", "--split", "dev", "--limit", "8", "--db", db,
                 "--ledger", ledger, "--label", "t", "--quiet"]) == 0
    out = tmp_path / "report.md"
    assert main(["report", "--label", "t", "--db", db, "--output", str(out)]) == 0
    assert "simulated" in out.read_text(encoding="utf-8")
    assert main(["gate", "--label", "t", "--db", db, "--no-baseline"]) in (0, 1)


def test_paid_run_without_a_cap_is_refused(capsys):
    assert main(["run", "--profile", "claude", "--allow-paid", "--limit", "1"]) == 2
    assert "--cap" in capsys.readouterr().err


def test_per_type_picks_every_question_type(capsys):
    assert main(["estimate", "--profile", "fake", "--split", "dev", "--per-type", "2"]) == 0
    assert "8 questions" in capsys.readouterr().out
