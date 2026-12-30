"""Cheap features of a question's text, shared by the heuristic and the classifier.

They read the question only: no model call, no answer, no golden-set label.
"""

from __future__ import annotations

import re

CALCULATION = (
    "how much", "cost", "price", "charge", "charged", "refund", "pay ", "bill", "fee",
    "credit", "total", "save", "what will", "what would",
)
CONDITION = (
    " if ", "can i", "can we", "can you", "eligible", "should", "will ", "would", "do we get",
    "do i get", "owed", "possible", "is that",
)
DATES = (" day", "days", "month", "months", "date", " ago", " left", "overdue", "year")

_NUMBER_RE = re.compile(r"\d[\d,.]*")

FEATURE_NAMES = (
    "words",
    "numbers",
    "two_or_more_numbers",
    "money_or_calculation",
    "number_and_calculation",
    "condition",
    "dates_or_durations",
    "question_marks",
    "has_and",
)


def _has(text: str, needles: tuple[str, ...]) -> bool:
    return any(needle in text for needle in needles)


def features(question: str) -> dict[str, float]:
    text = f" {' '.join(question.casefold().split())} "
    numbers = len(_NUMBER_RE.findall(text))
    calculation = _has(text, CALCULATION) or "$" in text
    return {
        "words": float(len(question.split())),
        "numbers": float(numbers),
        "two_or_more_numbers": float(numbers >= 2),
        "money_or_calculation": float(calculation),
        "number_and_calculation": float(calculation and numbers >= 1),
        "condition": float(_has(text, CONDITION)),
        "dates_or_durations": float(_has(text, DATES)),
        "question_marks": float(text.count("?")),
        "has_and": float(" and " in text),
    }
