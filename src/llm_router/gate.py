"""The regression gate: pass or fail a run against floors, ceilings and a committed baseline.

Adapted from rageval/gate.py (rag-evaluation-dashboard, MIT). Metrics are named
``<policy>.<metric>``, for example ``cascade.quality`` or ``cascade.cost_vs_strong``.

- **floors**: a metric must not fall below a value.
- **ceilings**: a metric must not rise above a value (cost, latency, share sent to strong).
- **max_drop**: a higher-is-better rate must not fall more than a tolerance below the baseline.
- **limits**: answering and judge failures.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

from .report import METRIC_INFO, format_value, metric_kind

DEFAULT_GATE_PATH = Path("config") / "gate.toml"
DEFAULT_BASELINE_PATH = Path("data") / "baseline.json"


def load_gate_config(path: Path = DEFAULT_GATE_PATH) -> dict[str, Any]:
    with Path(path).open("rb") as handle:
        config = tomllib.load(handle)
    for section in ("floors", "ceilings", "max_drop"):
        for name in config.get(section, {}):
            if name == "default":
                continue
            metric = name.split(".", 1)[-1]
            if "." not in name or metric not in METRIC_INFO:
                raise ValueError(f"{path} [{section}]: unknown metric '{name}'.")
    return config


def make_baseline(run: dict[str, Any]) -> dict[str, Any]:
    """The part of a run the gate compares against: small enough to commit and review."""
    return {
        "run_id": run["run_id"],
        "label": run["label"],
        "created_at": run["created_at"],
        "profile": run["profile"],
        "split": run["split"],
        "simulated": run["simulated"],
        "git_sha": run["git_sha"],
        "golden_hash": run["golden_hash"],
        "flat": run["summary"]["flat"],
    }


def load_baseline(path: Path = DEFAULT_BASELINE_PATH) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _check(name: str, kind: str, passed: bool | None, detail: str) -> dict[str, Any]:
    return {"name": name, "kind": kind, "passed": passed, "detail": detail}


def evaluate_gate(
    run: dict[str, Any], config: dict[str, Any], baseline: dict[str, Any] | None
) -> dict[str, Any]:
    flat = (run.get("summary") or {}).get("flat", {})
    checks: list[dict[str, Any]] = []
    checks.append(_check("run finished", "limit", run["status"] == "done",
                         f"status is '{run['status']}'"))

    limits = config.get("limits", {})
    for metric, limit_name in (("answer_errors", "max_answer_errors"),
                               ("judge_failures", "max_judge_failures")):
        allowed = int(limits.get(limit_name, 0))
        total = sum(int(v or 0) for k, v in flat.items() if k.endswith("." + metric))
        checks.append(_check(metric.replace("_", " "), "limit", total <= allowed,
                             f"{total} across all policies (allowed: {allowed})"))

    for section, compare, word in (("floors", lambda v, t: v >= t, "floor"),
                                   ("ceilings", lambda v, t: v <= t, "ceiling")):
        for name, threshold in config.get(section, {}).items():
            value = flat.get(name)
            kind = metric_kind(name)
            if value is None:
                checks.append(_check(name, word, False, "not measured in this run"))
                continue
            checks.append(_check(
                name, word, compare(value, threshold),
                f"{format_value(kind, value)} ({word} {format_value(kind, threshold)})",
            ))

    if baseline is None:
        checks.append(_check("baseline comparison", "baseline", None, "no baseline supplied"))
    elif baseline["golden_hash"] != run["golden_hash"] or baseline["split"] != run["split"]:
        checks.append(_check(
            "same questions as the baseline", "baseline", False,
            "the golden set or split differs from the baseline's: refresh the baseline with "
            "`llm-router baseline` in the same change",
        ))
    else:
        drops = dict(config.get("max_drop", {}))
        default = drops.pop("default", None)
        names = set(drops)
        if default is not None:
            names |= {k for k in flat if k.split(".", 1)[-1] in ("quality", "pass_rate")}
        for name in sorted(names):
            tolerance = float(drops.get(name, default))
            before, after = baseline["flat"].get(name), flat.get(name)
            if before is None or after is None:
                continue
            checks.append(_check(
                name, "max_drop", before - after <= tolerance + 1e-9,
                f"{format_value('rate', after)} vs baseline {format_value('rate', before)} "
                f"(allowed drop {tolerance:.1%})",
            ))
    return {
        "passed": all(check["passed"] is not False for check in checks),
        "baseline_run": baseline["run_id"] if baseline else None,
        "checks": checks,
    }


def gate_report(gate: dict[str, Any], run: dict[str, Any]) -> str:
    """Markdown, readable in a terminal and as a GitHub Actions job summary."""
    marks = {True: "PASS", False: "FAIL", None: "skip"}
    lines = [
        f"## Regression gate: {'PASSED' if gate['passed'] else 'FAILED'}",
        "",
        f"Run `{run['run_id']}`" + (f" ({run['label']})" if run["label"] else "")
        + (" - simulated with the fake client" if run["simulated"] else "")
        + (f", against baseline `{gate['baseline_run']}`" if gate["baseline_run"] else ""),
        "",
        "| Result | Check | Kind | Detail |",
        "|---|---|---|---|",
    ]
    order = {False: 0, True: 1, None: 2}
    for check in sorted(gate["checks"], key=lambda c: order[c["passed"]]):
        lines.append(
            f"| {marks[check['passed']]} | {check['name']} | {check['kind']} | {check['detail']} |"
        )
    return "\n".join(lines) + "\n"
