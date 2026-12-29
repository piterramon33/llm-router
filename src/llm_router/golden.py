"""The golden set: support questions about a fictional company, with reference answers.

Adapted from rageval/golden.py (rag-evaluation-dashboard, MIT): the JSONL loader, the golden
hash and the number-aware key-fact matcher. The schema is new: there is no retrieval here, so
items carry a difficulty label and a decline flag instead of gold passages.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

QUESTION_TYPES = ("lookup", "reasoning", "multi_step", "refusal")
DIFFICULTIES = ("easy", "medium", "hard")
SPLITS = ("dev", "heldout")

DEFAULT_GOLDEN_PATH = Path("data") / "golden.jsonl"
DEFAULT_SPLIT_PATH = Path("data") / "split.json"
DEFAULT_HANDBOOK_PATH = Path("data") / "handbook.md"

# Share of each question type kept out of all tuning. Fixed before any model ran.
HELDOUT_FRACTION = 0.4
_SPLIT_SALT = "llm-router-split-v1"


class GoldenItem(BaseModel):
    id: str
    type: Literal["lookup", "reasoning", "multi_step", "refusal"]
    difficulty: Literal["easy", "medium", "hard"]
    question: str
    expected_answer: str
    # Short strings a correct answer must contain; "a|b" accepts either spelling.
    key_facts: list[str] = Field(default_factory=list)
    # The right reply declines, says the handbook does not cover it, or corrects the premise.
    should_decline: bool = False

    @model_validator(mode="after")
    def _check(self) -> GoldenItem:
        if (self.type == "refusal") != self.should_decline:
            raise ValueError(f"{self.id}: should_decline must be true exactly for refusal items.")
        if self.type != "refusal" and not self.key_facts:
            raise ValueError(f"{self.id}: an answerable question needs at least one key fact.")
        return self


def load_golden(path: Path = DEFAULT_GOLDEN_PATH) -> list[GoldenItem]:
    """Read a JSONL golden set. Blank lines and ``//`` comment lines are skipped."""
    items: list[GoldenItem] = []
    seen: set[str] = set()
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        try:
            item = GoldenItem.model_validate(json.loads(line))
        except (json.JSONDecodeError, ValueError) as exc:
            raise ValueError(f"{path}:{number}: {exc}") from exc
        if item.id in seen:
            raise ValueError(f"{path}:{number}: duplicate id '{item.id}'.")
        seen.add(item.id)
        items.append(item)
    if not items:
        raise ValueError(f"{path} contains no questions.")
    return items


def golden_hash(items: list[GoldenItem]) -> str:
    """Fingerprint of the questions. Runs are only comparable when this matches."""
    payload = json.dumps(
        [item.model_dump(mode="json") for item in sorted(items, key=lambda i: i.id)],
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def make_split(items: list[GoldenItem], fraction: float = HELDOUT_FRACTION) -> dict[str, str]:
    """Deterministic stratified split: within each type, the ids with the smallest salted hash
    go to held-out. It depends on the ids only, never on any model's results."""
    split: dict[str, str] = {}
    for qtype in QUESTION_TYPES:
        ids = sorted(
            (item.id for item in items if item.type == qtype),
            key=lambda i: hashlib.sha256(f"{_SPLIT_SALT}:{i}".encode()).hexdigest(),
        )
        n_heldout = round(len(ids) * fraction)
        for position, item_id in enumerate(ids):
            split[item_id] = "heldout" if position < n_heldout else "dev"
    return dict(sorted(split.items()))


def load_split(path: Path = DEFAULT_SPLIT_PATH) -> dict[str, str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return dict(data["assignments"])


def select(
    items: list[GoldenItem], split: dict[str, str], which: str
) -> list[GoldenItem]:
    """The items of one split ("dev", "heldout") or all of them ("all")."""
    if which == "all":
        return list(items)
    if which not in SPLITS:
        raise ValueError(f"Unknown split '{which}'. Use dev, heldout or all.")
    missing = [item.id for item in items if item.id not in split]
    if missing:
        raise ValueError(f"Items missing from the split file: {missing}")
    return [item for item in items if split[item.id] == which]


def normalize(text: str) -> str:
    """Case-fold and collapse whitespace."""
    return " ".join(text.split()).casefold()


def fact_present(fact: str, answer: str) -> bool:
    """Whether a key fact (or any ``|``-separated alternative) appears in the answer.

    Number-aware boundaries: "$8" must not match inside "$80", nor "30 days" inside
    "130 days". A fact ending in a letter may be followed by more letters ("Canad" matches
    "Canadian").
    """
    haystack = normalize(answer)
    for alternative in fact.split("|"):
        needle = normalize(alternative)
        if not needle:
            continue
        pattern = r"(?<![\w.,/])" + re.escape(needle)
        if needle[-1].isdigit():
            pattern += r"(?!\w|[.,/]\d)"
        if needle[0] == "$":
            pattern = re.escape(needle) + (r"(?!\w|[.,/]\d)" if needle[-1].isdigit() else "")
        if re.search(pattern, haystack):
            return True
    return False


def key_fact_coverage(key_facts: list[str], answer: str) -> float | None:
    """Share of the item's key facts present in the answer, or None when it lists none."""
    if not key_facts:
        return None
    return sum(fact_present(fact, answer) for fact in key_facts) / len(key_facts)
