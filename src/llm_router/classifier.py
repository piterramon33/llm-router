"""A small offline difficulty classifier: logistic regression on question-text features.

Pure Python on purpose: it trains in milliseconds on a few dozen questions, needs no
dependency, costs nothing per question, and gives the same output on every machine.

It is trained on the dev split only, with one of two targets:

- ``difficulty``: the author's label, 1 for "hard" questions. Available before any model ran.
- ``cheap_fails``: 1 where the cheap tier's answer did not pass the judge in a dev run.

The threshold is chosen from leave-one-out predictions on dev, so the choice is not made on
the same predictions the model was fitted to.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .features import FEATURE_NAMES, features

DEFAULT_CLASSIFIER_PATH = Path("config") / "policies" / "classifier.json"


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp = math.exp(value)
    return exp / (1.0 + exp)


@dataclass
class DifficultyModel:
    weights: list[float]
    bias: float
    means: list[float]
    stds: list[float]
    threshold: float = 0.5
    target: str = "difficulty"
    feature_names: list[str] = field(default_factory=lambda: list(FEATURE_NAMES))
    trained_on: dict[str, Any] = field(default_factory=dict)

    def _vector(self, question: str) -> list[float]:
        values = features(question)
        return [
            (values[name] - mean) / std
            for name, mean, std in zip(self.feature_names, self.means, self.stds, strict=True)
        ]

    def probability(self, question: str) -> float:
        vector = self._vector(question)
        return _sigmoid(self.bias + sum(w * x for w, x in zip(self.weights, vector, strict=True)))

    def save(self, path: Path = DEFAULT_CLASSIFIER_PATH) -> None:
        Path(path).write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8",
                              newline="\n")

    @classmethod
    def load(cls, path: Path = DEFAULT_CLASSIFIER_PATH) -> DifficultyModel:
        return cls(**json.loads(Path(path).read_text(encoding="utf-8")))


def fit(
    questions: list[str],
    labels: list[int],
    l2: float = 1.0,
    steps: int = 3000,
    learning_rate: float = 0.1,
) -> DifficultyModel:
    """Batch gradient descent on the L2-regularised log loss, over standardised features."""
    if len(questions) != len(labels) or not questions:
        raise ValueError("Need one label per question, and at least one question.")
    rows = [[features(q)[name] for name in FEATURE_NAMES] for q in questions]
    n, d = len(rows), len(FEATURE_NAMES)
    means = [sum(row[j] for row in rows) / n for j in range(d)]
    stds = [
        math.sqrt(sum((row[j] - means[j]) ** 2 for row in rows) / n) or 1.0 for j in range(d)
    ]
    x = [[(row[j] - means[j]) / stds[j] for j in range(d)] for row in rows]
    weights = [0.0] * d
    bias = 0.0
    for _ in range(steps):
        grad_w = [l2 * w / n for w in weights]
        grad_b = 0.0
        for row, label in zip(x, labels, strict=True):
            error = _sigmoid(bias + sum(w * v for w, v in zip(weights, row, strict=True))) - label
            for j in range(d):
                grad_w[j] += error * row[j] / n
            grad_b += error / n
        weights = [w - learning_rate * g for w, g in zip(weights, grad_w, strict=True)]
        bias -= learning_rate * grad_b
    return DifficultyModel(weights=weights, bias=bias, means=means, stds=stds)


def leave_one_out(questions: list[str], labels: list[int], **kwargs: Any) -> list[float]:
    """For each question, the probability from a model fitted without it."""
    probabilities = []
    for index in range(len(questions)):
        rest_q = questions[:index] + questions[index + 1:]
        rest_y = labels[:index] + labels[index + 1:]
        if len(set(rest_y)) < 2:
            probabilities.append(float(sum(rest_y) / max(len(rest_y), 1)))
            continue
        probabilities.append(fit(rest_q, rest_y, **kwargs).probability(questions[index]))
    return probabilities


def ids_fingerprint(ids: list[str]) -> str:
    return hashlib.sha256(",".join(sorted(ids)).encode()).hexdigest()[:12]
