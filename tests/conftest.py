from pathlib import Path

import pytest

from llm_router.golden import load_golden

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def items():
    return load_golden(ROOT / "data" / "golden.jsonl")


@pytest.fixture
def ledger(tmp_path):
    from llm_router.ledger import Ledger

    return Ledger(tmp_path / "ledger.db")
