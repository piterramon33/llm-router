import json
from pathlib import Path

import pytest

from llm_router.golden import (
    GoldenItem,
    fact_present,
    golden_hash,
    key_fact_coverage,
    load_golden,
    load_split,
    make_split,
    select,
)

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "data" / "golden.jsonl"
SPLIT = ROOT / "data" / "split.json"


def test_golden_set_loads_with_all_slices():
    items = load_golden(GOLDEN)
    assert 60 <= len(items) <= 100
    assert {i.type for i in items} == {"lookup", "reasoning", "multi_step", "refusal"}
    assert {i.difficulty for i in items} == {"easy", "medium", "hard"}


def test_committed_split_matches_the_rule_and_the_golden_set():
    items = load_golden(GOLDEN)
    split = load_split(SPLIT)
    assert split == make_split(items)
    assert json.loads(SPLIT.read_text(encoding="utf-8"))["golden_hash"] == golden_hash(items)
    heldout = select(items, split, "heldout")
    dev = select(items, split, "dev")
    assert len(heldout) + len(dev) == len(items)
    assert {i.type for i in heldout} == {"lookup", "reasoning", "multi_step", "refusal"}


def test_every_reference_answer_contains_its_own_key_facts():
    for item in load_golden(GOLDEN):
        assert key_fact_coverage(item.key_facts, item.expected_answer) in (None, 1.0), item.id


@pytest.mark.parametrize(
    ("fact", "answer", "expected"),
    [
        ("$8|8.00", "That is $80.", False),
        ("$8|8.00", "It costs $8.00 in total.", True),
        ("$80|80", "The fee is $80.", True),
        ("30 days", "after 130 days", False),
        ("30 days", "within 30 days.", True),
        ("Canad", "US and Canadian numbers", True),
        ("$39|39", "It's $390 a year.", False),
    ],
)
def test_fact_matching_respects_number_boundaries(fact, answer, expected):
    assert fact_present(fact, answer) is expected


def test_refusal_flag_must_match_type():
    with pytest.raises(ValueError):
        GoldenItem(id="x", type="lookup", difficulty="easy", question="q",
                   expected_answer="a", key_facts=["a"], should_decline=True)
    with pytest.raises(ValueError):
        GoldenItem(id="y", type="reasoning", difficulty="easy", question="q", expected_answer="a")
