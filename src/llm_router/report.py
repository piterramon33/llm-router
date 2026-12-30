"""Roll per-question rows up into per-policy numbers, overall and by slice."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

REFERENCE_STRONG = "always-strong"
REFERENCE_CHEAP = "always-cheap"

# name -> (label, kind, higher_is_better). kind sets formatting: rate, usd, ms, count.
METRIC_INFO: dict[str, tuple[str, str, bool]] = {
    "quality": ("Quality (judge score)", "rate", True),
    "pass_rate": ("Answers that pass", "rate", True),
    "key_fact_rate": ("Key facts stated", "rate", True),
    "cost_per_question_usd": ("Cost per question", "usd", False),
    "cost_total_usd": ("Routing cost, all questions", "usd", False),
    "latency_p50_ms": ("Latency p50", "ms", False),
    "latency_p95_ms": ("Latency p95", "ms", False),
    "share_strong": ("Sent to the strong tier", "rate", False),
    "share_cheap": ("Answered by the cheap tier", "rate", True),
    "cost_vs_strong": ("Cost relative to always-strong", "ratio", False),
    "quality_vs_strong": ("Quality minus always-strong", "delta", True),
    "answer_errors": ("Answering calls that failed", "count", False),
    "judge_failures": ("Judge calls that failed", "count", False),
    "n": ("Questions", "count", True),
}
JUDGE_FAILED = ("refused", "truncated", "error")


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def policy_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [r["score"] for r in rows if r["score"] is not None]
    graded = [r for r in rows if r["score"] is not None]
    costs = [r["cost_usd"] for r in rows]
    known_costs = [c for c in costs if c is not None]
    latencies = [r["latency_ms"] for r in rows if r["latency_ms"] is not None]
    facts = [r["key_facts"] for r in rows if r.get("key_facts") is not None]
    n = len(rows)
    unpriced = len(known_costs) < len(costs)
    return {
        "n": n,
        "quality": _mean(scored),
        "pass_rate": _mean([1.0 if r["verdict"] == "pass" else 0.0 for r in graded]),
        "key_fact_rate": _mean(facts),
        "cost_per_question_usd": None if unpriced or not n else sum(known_costs) / n,
        "cost_total_usd": None if unpriced else sum(known_costs),
        "latency_p50_ms": percentile(latencies, 0.50),
        "latency_p95_ms": percentile(latencies, 0.95),
        "share_strong": _mean([1.0 if r["answered_by"] != "cheap" else 0.0 for r in rows]),
        "share_cheap": _mean([1.0 if r["answered_by"] == "cheap" else 0.0 for r in rows]),
        "answer_errors": sum(1 for r in rows if r["status"] != "ok"),
        "judge_failures": sum(1 for r in rows if (r["grade"] or {}).get("status") in JUDGE_FAILED),
        "judge_cost_usd": sum(r["judge_cost_usd"] or 0.0 for r in rows),
    }


def _relative(metrics: dict[str, dict[str, Any]]) -> None:
    strong = metrics.get(REFERENCE_STRONG)
    if not strong:
        return
    for values in metrics.values():
        base_cost, cost = strong.get("cost_total_usd"), values.get("cost_total_usd")
        values["cost_vs_strong"] = cost / base_cost if cost is not None and base_cost else None
        base_q, quality = strong.get("quality"), values.get("quality")
        values["quality_vs_strong"] = (
            quality - base_q if quality is not None and base_q is not None else None
        )


def summarize(rows: list[dict[str, Any]], policy_order: list[str] | None = None) -> dict[str, Any]:
    by_policy: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_policy[row["policy"]].append(row)
    order = [p for p in (policy_order or sorted(by_policy)) if p in by_policy]
    overall = {policy: policy_metrics(by_policy[policy]) for policy in order}
    _relative(overall)
    slices: dict[str, dict[str, dict[str, Any]]] = {}
    for field in ("qtype", "difficulty"):
        for policy in order:
            groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in by_policy[policy]:
                groups[row[field]].append(row)
            for value, group in groups.items():
                metrics = policy_metrics(group)
                slices.setdefault(f"{field}={value}", {})[policy] = {
                    key: metrics[key]
                    for key in ("n", "quality", "pass_rate", "cost_per_question_usd",
                                "share_strong")
                }
    flat = {f"{policy}.{name}": value for policy, values in overall.items()
            for name, value in values.items()}
    return {"policies": order, "overall": overall, "slices": slices, "flat": flat}


def format_value(kind: str, value: float | None) -> str:
    if value is None:
        return "n/a"
    if kind == "rate":
        return f"{value:.1%}"
    if kind == "delta":
        return f"{value * 100:+.1f} pts"
    if kind == "ratio":
        return f"{value:.0%}"
    if kind == "usd":
        return f"${value:.5f}" if abs(value) < 0.01 else f"${value:.4f}"
    if kind == "ms":
        return f"{value / 1000:.1f} s" if value >= 1000 else f"{value:.0f} ms"
    return f"{value:.0f}"


def metric_kind(name: str) -> str:
    metric = name.split(".", 1)[-1]
    return METRIC_INFO.get(metric, ("", "rate", True))[1]


TABLE_METRICS = ("quality", "pass_rate", "cost_per_question_usd", "cost_vs_strong",
                 "quality_vs_strong", "latency_p50_ms", "latency_p95_ms", "share_strong")


def markdown_table(summary: dict[str, Any]) -> str:
    header = "| Policy | " + " | ".join(METRIC_INFO[m][0] for m in TABLE_METRICS) + " |"
    lines = [header, "|---|" + "---|" * len(TABLE_METRICS)]
    for policy in summary["policies"]:
        values = summary["overall"][policy]
        cells = [format_value(METRIC_INFO[m][1], values.get(m)) for m in TABLE_METRICS]
        lines.append(f"| {policy} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def slice_table(summary: dict[str, Any], prefix: str) -> str:
    keys = sorted(k for k in summary["slices"] if k.startswith(prefix + "="))
    policies = summary["policies"]
    lines = ["| Slice | n | " + " | ".join(policies) + " |",
             "|---|---|" + "---|" * len(policies)]
    for key in keys:
        cells = summary["slices"][key]
        n = next(iter(cells.values()))["n"]
        quality = [format_value("rate", cells.get(p, {}).get("quality")) for p in policies]
        lines.append(f"| {key.split('=', 1)[1]} | {n} | " + " | ".join(quality) + " |")
    return "\n".join(lines) + "\n"


def pareto(summary: dict[str, Any]) -> list[str]:
    """Policies not beaten on both quality and cost by another policy."""
    points = {
        p: (v.get("quality"), v.get("cost_per_question_usd"))
        for p, v in summary["overall"].items()
    }
    frontier = []
    for policy, (quality, cost) in points.items():
        if quality is None or cost is None:
            continue
        dominated = any(
            oq is not None and oc is not None and oq >= quality and oc <= cost
            and (oq > quality or oc < cost)
            for other, (oq, oc) in points.items() if other != policy
        )
        if not dominated:
            frontier.append(policy)
    return frontier
