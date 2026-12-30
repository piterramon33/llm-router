"""An offline, deterministic stand-in for real models: tests, CI and the local demo.

It is a simulation, not a model. It knows the golden set and plays three roles:

- **answer** (``fake-cheap``, ``fake-strong``): returns the reference answer when a seeded
  draw falls under the model's skill for that question's difficulty and type, otherwise a
  confident wrong reply. The cheap model is weaker on hard and multi-step questions.
- **self_check**: flags a wrong draft for escalation most of the time and a right one rarely,
  like an imperfect reviewer.
- **judge** (``fake-judge``): grades with the golden set's key facts and decline rule.

Token counts and latencies are made up from text length so cost and latency comparisons
have the right shape. Every number a fake run produces is labelled simulated.
"""

from __future__ import annotations

import hashlib
import json
import re

from ..golden import GoldenItem, fact_present, key_fact_coverage
from .base import Completion, Request

# Probability of a correct answer by difficulty, and the drop for each question type.
SKILL: dict[str, dict[str, float]] = {
    "fake-cheap": {"easy": 0.95, "medium": 0.72, "hard": 0.35},
    "fake-strong": {"easy": 0.98, "medium": 0.94, "hard": 0.86},
}
TYPE_PENALTY: dict[str, dict[str, float]] = {
    "fake-cheap": {"lookup": 0.0, "reasoning": 0.05, "multi_step": 0.18, "refusal": 0.08},
    "fake-strong": {"lookup": 0.0, "reasoning": 0.02, "multi_step": 0.05, "refusal": 0.02},
}
EFFORT_PENALTY = {"low": 0.06, "medium": 0.0, "high": -0.02}
# Self-check: chance of escalating a draft that is wrong / right.
CHECK_CATCHES_WRONG = 0.8
CHECK_FLAGS_RIGHT = 0.12
# Simulated thinking tokens and latency per output token (ms), plus fixed overhead (ms).
THINKING = {"answer": {"fake-cheap": 120, "fake-strong": 320}, "self_check": 90, "judge": 250}
# Lower effort means less thinking, which is billed as output.
EFFORT_THINKING = {"low": 0.4, "medium": 1.0, "high": 1.6}
LATENCY = {"fake-cheap": (450.0, 4.0), "fake-strong": (1600.0, 11.0), "fake-judge": (2400.0, 14.0)}

DECLINE_MARKERS = (
    "does not cover", "doesn't cover", "does not say", "doesn't say", "does not mention",
    "doesn't mention", "not mentioned", "no information", "can't share", "cannot share",
    "can't confirm", "cannot confirm", "can't tell", "cannot tell", "i can't", "i cannot",
    "it doesn't", "it does not", "it isn't", "is not available", "only on business",
    "business only", "does not list", "doesn't list", "does not give", "lists no",
    "says nothing",
)

_TAG_RE = re.compile(r"<(?P<tag>[a-z_]+)>\n(?P<body>.*?)\n</(?P=tag)>", re.DOTALL)


def _draw(*parts: str) -> float:
    digest = hashlib.sha256(":".join(parts).encode("utf-8")).hexdigest()
    return int(digest[:13], 16) / float(16**13)


def _tags(text: str) -> dict[str, str]:
    return {m.group("tag"): m.group("body") for m in _TAG_RE.finditer(text)}


def declines(answer: str) -> bool:
    text = " ".join(answer.casefold().split())
    return any(marker in text for marker in DECLINE_MARKERS)


def wrong_answer(item: GoldenItem) -> str:
    """A confident reply that misses the key facts (or, for a refusal item, invents an answer)."""
    if item.should_decline:
        return "Yes, that's supported on every plan. You'll find it under Settings, Billing."
    return "That depends on your billing settings; it is usually included at no extra charge."


class FakeClient:
    provider = "fake"

    def __init__(self, items: list[GoldenItem]) -> None:
        self.by_question = {item.question.strip(): item for item in items}

    def _item(self, question: str) -> GoldenItem:
        item = self.by_question.get(question.strip())
        if item is None:
            raise KeyError("The fake client only answers golden-set questions.")
        return item

    def _completion(self, request: Request, text: str, thinking: int) -> Completion:
        thinking = int(thinking * EFFORT_THINKING.get(request.effort or "medium", 1.0))
        output_tokens = len(text) // 4 + thinking
        base, per_token = LATENCY.get(request.model, (1000.0, 8.0))
        return Completion(
            text=text,
            status="ok",
            model=request.model,
            stop_reason="end_turn",
            usage={
                # The system prompt is assumed already cached; only the user turn is new input.
                "input_tokens": len(request.user) // 4 + 8,
                "cache_read_input_tokens": len(request.system) // 4,
                "output_tokens": output_tokens,
            },
            latency_ms=round(base + per_token * output_tokens, 1),
        )

    def complete(self, request: Request) -> Completion:
        tags = _tags(request.user)
        item = self._item(tags.get("question", ""))
        if request.purpose == "answer":
            if request.model not in SKILL:
                raise KeyError(f"The fake client has no answering model '{request.model}'.")
            skill = (
                SKILL[request.model][item.difficulty]
                - TYPE_PENALTY[request.model][item.type]
                - EFFORT_PENALTY.get(request.effort or "medium", 0.0)
            )
            # One draw per (model, question): lower effort only lowers the bar, so it never helps.
            correct = _draw(request.model, item.id) < skill
            text = item.expected_answer if correct else wrong_answer(item)
            return self._completion(request, text, THINKING["answer"][request.model])
        if request.purpose == "self_check":
            draft = tags.get("draft_reply", "")
            draft_right = draft.strip() == item.expected_answer.strip()
            threshold = CHECK_FLAGS_RIGHT if draft_right else CHECK_CATCHES_WRONG
            escalate = _draw("check", request.model, item.id, draft) < threshold
            body = {"reason": "Simulated review.", "verdict": "escalate" if escalate else "keep"}
            return self._completion(request, json.dumps(body), THINKING["self_check"])
        if request.purpose == "judge":
            answer = tags.get("answer", "")
            if item.should_decline:
                passed = declines(answer) and all(fact_present(f, answer) for f in item.key_facts)
                verdict = "pass" if passed else "fail"
            else:
                coverage = key_fact_coverage(item.key_facts, answer) or 0.0
                verdict = "pass" if coverage == 1.0 else "partial" if coverage > 0 else "fail"
            body = {"reason": "Simulated grade from key facts.", "verdict": verdict}
            return self._completion(request, json.dumps(body), THINKING["judge"])
        raise ValueError(f"The fake client has no role '{request.purpose}'.")
