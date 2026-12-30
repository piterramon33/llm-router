"""Routing policies: each decides, per question, which model's answer is returned.

Every policy asks through the same gateway, so a question the cheap tier already answered
for one policy is answered from the ledger for the next, at the cost recorded when it was
first paid for. A policy's cost and latency include its own routing calls (the cascade's
self-check), not just the answering calls.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .classifier import DEFAULT_CLASSIFIER_PATH, DifficultyModel
from .clients.base import Request
from .config import DEFAULT_POLICY_DIR, Profile, Tier, load_toml
from .features import features
from .golden import GoldenItem
from .ledger import Gateway
from .prompts import (
    SELF_CHECK_SCHEMA,
    answer_system,
    answer_user,
    self_check_system,
    self_check_user,
)


@dataclass
class CallRecord:
    purpose: str
    tier: str
    model: str
    status: str
    cost_usd: float | None
    latency_ms: float
    usage: dict[str, int]
    cached: bool
    key: str


@dataclass
class Decision:
    answer: str
    status: str
    # Which tier's answer was returned, and the path taken (cheap, strong, cheap>strong).
    answered_by: str
    route: str
    calls: list[CallRecord] = field(default_factory=list)
    notes: dict[str, Any] = field(default_factory=dict)

    @property
    def cost_usd(self) -> float | None:
        costs = [call.cost_usd for call in self.calls]
        return None if any(cost is None for cost in costs) else float(sum(costs))

    @property
    def latency_ms(self) -> float:
        # Calls run one after another, so the user waits for all of them.
        return float(sum(call.latency_ms for call in self.calls))

    def to_json(self) -> dict[str, Any]:
        return {**asdict(self), "cost_usd": self.cost_usd, "latency_ms": self.latency_ms}


class Context:
    """What a policy needs: the gateway, the tiers and the handbook-bearing prompts."""

    def __init__(self, gateway: Gateway, profile: Profile, handbook: str) -> None:
        self.gateway = gateway
        self.profile = profile
        self.answer_system = answer_system(handbook)
        self.check_system = self_check_system(handbook)

    def tier(self, name: str) -> Tier:
        return self.profile.tiers[name]

    def _record(self, purpose: str, tier: Tier, request: Request) -> tuple[str, CallRecord]:
        result = self.gateway.call(request)
        completion = result.completion
        record = CallRecord(
            purpose=purpose, tier=tier.name, model=completion.model, status=completion.status,
            cost_usd=result.cost_usd, latency_ms=completion.latency_ms, usage=completion.usage,
            cached=result.cached, key=result.key,
        )
        return completion.text, record

    def answer(self, tier_name: str, question: str) -> tuple[str, CallRecord]:
        tier = self.tier(tier_name)
        request = Request(
            model=tier.model, system=self.answer_system, user=answer_user(question),
            max_tokens=tier.max_tokens, effort=tier.effort, purpose="answer",
        )
        return self._record("answer", tier, request)

    def self_check(self, tier_name: str, question: str, draft: str) -> tuple[str, CallRecord]:
        tier = self.tier(tier_name)
        request = Request(
            model=tier.model, system=self.check_system, user=self_check_user(question, draft),
            max_tokens=tier.max_tokens, effort=tier.effort, json_schema=SELF_CHECK_SCHEMA,
            purpose="self_check",
        )
        return self._record("self_check", tier, request)


class Policy(Protocol):
    name: str

    def describe(self) -> dict[str, Any]: ...

    def route(self, item: GoldenItem, ctx: Context) -> Decision: ...


def _single(ctx: Context, tier: str, question: str, route: str | None = None,
            notes: dict[str, Any] | None = None) -> Decision:
    text, record = ctx.answer(tier, question)
    return Decision(answer=text, status=record.status, answered_by=tier, route=route or tier,
                    calls=[record], notes=notes or {})


class Always:
    """Reference point: every question to one tier."""

    def __init__(self, tier: str, name: str | None = None) -> None:
        self.tier = tier
        self.name = name or f"always-{tier.replace('_', '-')}"

    def describe(self) -> dict[str, Any]:
        return {"kind": "reference", "tier": self.tier}

    def route(self, item: GoldenItem, ctx: Context) -> Decision:
        return _single(ctx, self.tier, item.question)


class Heuristic:
    """Weighted keyword and number rules on the question text."""

    name = "heuristic"

    def __init__(self, config: dict[str, Any]) -> None:
        self.threshold = float(config["threshold"])
        self.weights = {key: float(value) for key, value in config["weights"].items()}
        self.long_words = int(config.get("params", {}).get("long_words", 25))

    @classmethod
    def from_file(cls, path: Path = DEFAULT_POLICY_DIR / "heuristic.toml") -> Heuristic:
        return cls(load_toml(path))

    def describe(self) -> dict[str, Any]:
        return {"kind": "heuristic", "threshold": self.threshold, "weights": self.weights,
                "long_words": self.long_words}

    def score(self, question: str) -> float:
        values = features(question)
        flags = {
            "two_or_more_numbers": values["two_or_more_numbers"],
            "money_or_calculation": values["money_or_calculation"],
            "number_and_calculation": values["number_and_calculation"],
            "condition": values["condition"],
            "long_question": float(values["words"] >= self.long_words),
            "dates_or_durations": values["dates_or_durations"],
        }
        unknown = set(self.weights) - set(flags)
        if unknown:
            raise ValueError(f"Unknown heuristic rule(s): {sorted(unknown)}")
        return sum(self.weights.get(name, 0.0) * value for name, value in flags.items())

    def route(self, item: GoldenItem, ctx: Context) -> Decision:
        score = self.score(item.question)
        tier = "strong" if score >= self.threshold else "cheap"
        return _single(ctx, tier, item.question, notes={"score": score})


class Classifier:
    """Escalate when the difficulty model's probability reaches its threshold."""

    name = "classifier"

    def __init__(self, model: DifficultyModel) -> None:
        self.model = model

    @classmethod
    def from_file(cls, path: Path = DEFAULT_CLASSIFIER_PATH) -> Classifier:
        return cls(DifficultyModel.load(path))

    def describe(self) -> dict[str, Any]:
        return {"kind": "classifier", "threshold": self.model.threshold,
                "target": self.model.target, "trained_on": self.model.trained_on}

    def route(self, item: GoldenItem, ctx: Context) -> Decision:
        probability = self.model.probability(item.question)
        tier = "strong" if probability >= self.model.threshold else "cheap"
        return _single(ctx, tier, item.question, notes={"p_hard": round(probability, 4)})


class Cascade:
    """Cheap answer, cheap self-check, strong answer only when the check says escalate."""

    name = "cascade"

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        config = config or {}
        self.check_tier = str(config.get("check_tier", "self_check"))
        self.escalate_on_status = tuple(
            config.get("escalate_on_status", ["refused", "truncated", "error"])
        )
        self.on_check_failure = str(config.get("on_check_failure", "escalate"))

    @classmethod
    def from_file(cls, path: Path = DEFAULT_POLICY_DIR / "cascade.toml") -> Cascade:
        return cls(load_toml(path))

    def describe(self) -> dict[str, Any]:
        return {"kind": "cascade", "check_tier": self.check_tier,
                "escalate_on_status": list(self.escalate_on_status),
                "on_check_failure": self.on_check_failure}

    def route(self, item: GoldenItem, ctx: Context) -> Decision:
        draft, draft_call = ctx.answer("cheap", item.question)
        calls = [draft_call]
        notes: dict[str, Any] = {}
        if draft_call.status in self.escalate_on_status:
            escalate = True
            notes["why"] = f"draft {draft_call.status}"
        else:
            verdict_text, check_call = ctx.self_check(self.check_tier, item.question, draft)
            calls.append(check_call)
            verdict = None
            if check_call.status == "ok":
                try:
                    verdict = json.loads(verdict_text).get("verdict")
                except (json.JSONDecodeError, AttributeError):
                    verdict = None
            if verdict in ("keep", "escalate"):
                escalate = verdict == "escalate"
                notes["why"] = f"self-check: {verdict}"
            else:
                escalate = self.on_check_failure == "escalate"
                notes["why"] = f"self-check failed ({check_call.status})"
        if not escalate:
            return Decision(answer=draft, status=draft_call.status, answered_by="cheap",
                            route="cheap", calls=calls, notes=notes)
        text, strong_call = ctx.answer("strong", item.question)
        calls.append(strong_call)
        return Decision(answer=text, status=strong_call.status, answered_by="strong",
                        route="cheap>strong", calls=calls, notes=notes)


POLICY_NAMES = (
    "always-cheap", "always-strong", "always-strong-low", "heuristic", "classifier", "cascade",
)


def build_policies(names: list[str], policy_dir: Path = DEFAULT_POLICY_DIR) -> list[Policy]:
    policies: list[Policy] = []
    for name in names:
        if name == "always-cheap":
            policies.append(Always("cheap"))
        elif name == "always-strong":
            policies.append(Always("strong"))
        elif name == "always-strong-low":
            policies.append(Always("strong_low"))
        elif name == "heuristic":
            policies.append(Heuristic.from_file(policy_dir / "heuristic.toml"))
        elif name == "classifier":
            policies.append(Classifier.from_file(policy_dir / "classifier.json"))
        elif name == "cascade":
            policies.append(Cascade.from_file(policy_dir / "cascade.toml"))
        else:
            raise ValueError(f"Unknown policy '{name}'. Use any of {POLICY_NAMES}.")
    return policies
