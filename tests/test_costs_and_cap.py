import json

import pytest

from llm_router.clients.base import Completion, Request
from llm_router.ledger import Budget, BudgetExceeded, Gateway
from llm_router.pricing import PRICES_CHECKED_ON, cost_usd, worst_case_usd


def test_cost_comes_from_usage_and_verified_prices():
    usage = {"input_tokens": 10_000, "output_tokens": 10_000}
    assert cost_usd("claude-haiku-5-5", usage) == pytest.approx(0.006)
    assert cost_usd("claude-sonnet-5-6", usage) == pytest.approx(0.12)
    assert cost_usd("claude-opus-5-6", usage) == pytest.approx(0.24)
    assert PRICES_CHECKED_ON == "2026-12-29"


def test_cache_tokens_are_priced_separately():
    usage = {"input_tokens": 0, "cache_read_input_tokens": 1_000_000,
             "cache_creation_input_tokens": 1_000_000, "output_tokens": 0}
    assert cost_usd("claude-sonnet-5-6", usage) == pytest.approx(0.10 + 2.50)


def test_haiku_long_prompts_use_the_higher_tier():
    short = {"input_tokens": 100_000, "output_tokens": 0}
    long = {"input_tokens": 100_001, "output_tokens": 0}
    assert cost_usd("claude-haiku-5-5", short) == pytest.approx(0.01)
    assert cost_usd("claude-haiku-5-5", long) == pytest.approx(100_001 * 0.50 / 1e6)


def test_unknown_model_is_unpriced_not_free():
    assert cost_usd("some-model", {"input_tokens": 10}) is None
    assert cost_usd("some-model", {}) == 0.0
    assert worst_case_usd("some-model", 100, 100) is None


def test_price_override_file(tmp_path, monkeypatch):
    path = tmp_path / "prices.json"
    path.write_text(json.dumps({"gemini-test": {"input": 1.0, "output": 2.0}}))
    monkeypatch.setenv("LLM_ROUTER_PRICES", str(path))
    assert cost_usd("gemini-test", {"input_tokens": 1_000_000}) == pytest.approx(1.0)


def test_worst_case_is_an_upper_bound_of_a_real_call():
    # 4,000 characters is about 1,000-1,300 real tokens; the bound assumes 2,064 at cache-write.
    bound = worst_case_usd("claude-sonnet-5-6", 4000, 1000)
    actual = cost_usd("claude-sonnet-5-6", {"cache_creation_input_tokens": 1300,
                                             "output_tokens": 1000})
    assert bound > actual


class CountingClient:
    provider = "stub"

    def __init__(self):
        self.calls = 0

    def complete(self, request):
        self.calls += 1
        return Completion(text="ok", status="ok", model=request.model,
                          usage={"input_tokens": 1000, "output_tokens": 1000})


def _request(n=0):
    return Request(model="claude-sonnet-5-6", system="s", user=f"question {n}", max_tokens=1000)


def test_cap_stops_before_the_call_that_could_exceed_it(ledger):
    client = CountingClient()
    # Each call costs $0.012 and reserves about $0.0104 + ... ; a 2.5-call cap allows 2 calls.
    reserve = worst_case_usd("claude-sonnet-5-6", len("s") + len("question 0") + 2, 1000)
    cap = 0.012 * 2 + reserve * 0.5
    gateway = Gateway(client, ledger, Budget(cap), "run-a")
    gateway.call(_request(0))
    gateway.call(_request(1))
    with pytest.raises(BudgetExceeded):
        gateway.call(_request(2))
    assert client.calls == 2
    assert gateway.budget.spent_usd <= cap


def test_resume_reuses_finished_calls_and_keeps_counting_spend(ledger):
    client = CountingClient()
    first = Gateway(client, ledger, Budget(1.0), "run-a")
    first.call(_request(0))
    # A new process: spend is read back from the ledger, and the finished call is not re-billed.
    second = Gateway(client, ledger, Budget(1.0, ledger.spent("run-a")), "run-a")
    result = second.call(_request(0))
    assert result.cached and client.calls == 1
    assert second.budget.spent_usd == pytest.approx(0.012)


def test_errors_are_retried_not_reused(ledger):
    class Flaky(CountingClient):
        def complete(self, request):
            self.calls += 1
            if self.calls == 1:
                return Completion(text="", status="error", model=request.model, error="boom")
            return Completion(text="ok", status="ok", model=request.model, usage={})

    client = Flaky()
    gateway = Gateway(client, ledger, Budget(1.0), "run-a")
    assert gateway.call(_request()).completion.status == "error"
    assert gateway.call(_request()).completion.status == "ok"
    assert client.calls == 2


def test_unpriced_model_is_refused_before_any_call(ledger):
    client = CountingClient()
    gateway = Gateway(client, ledger, Budget(100.0), "run-a")
    with pytest.raises(BudgetExceeded):
        gateway.call(Request(model="mystery", system="s", user="u", max_tokens=10))
    assert client.calls == 0


def test_offline_only_never_calls(ledger):
    client = CountingClient()
    gateway = Gateway(client, ledger, Budget(100.0), "run-a", offline_only=True)
    with pytest.raises(BudgetExceeded):
        gateway.call(_request())
    assert client.calls == 0
