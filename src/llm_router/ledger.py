"""The call ledger, the spending cap and the gateway every model call goes through.

- **Ledger:** every completed call is stored in SQLite under a key made of the provider and
  everything in the request. Asking the same thing again is answered from the ledger at no
  cost, so an interrupted run resumes without paying twice for finished calls, and every
  routing policy can be scored on the same answers.
- **Budget:** a hard cap in dollars for one budget tag (normally one evaluation run, across
  all its resumes). Before a paid call, its worst-case cost is reserved; if the money already
  spent plus that reserve would pass the cap, the call is not made and ``BudgetExceeded`` is
  raised.
- **Gateway:** ledger lookup, then budget check, then the call, then pricing and storage.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .clients.base import Completion, ModelClient, Request
from .pricing import cost_usd, worst_case_usd

DEFAULT_LEDGER_PATH = Path(".llm-router") / "ledger.db"

# Results worth keeping. An error is stored for the record but retried on the next request.
_REUSABLE = ("ok", "refused", "truncated")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    key             TEXT PRIMARY KEY,
    provider        TEXT NOT NULL,
    purpose         TEXT NOT NULL,
    model_requested TEXT NOT NULL,
    model_served    TEXT,
    effort          TEXT,
    status          TEXT NOT NULL,
    stop_reason     TEXT,
    text            TEXT,
    usage_json      TEXT,
    cost_usd        REAL,
    -- What counted against the cap: the cost, or the reserve when the cost is unknown.
    charged_usd     REAL NOT NULL DEFAULT 0,
    latency_ms      REAL,
    error           TEXT,
    budget_tag      TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS calls_budget ON calls(budget_tag);
"""


class BudgetExceeded(RuntimeError):
    """The next call could take spending past the cap. Nothing was sent."""


class Ledger:
    def __init__(self, path: Path = DEFAULT_LEDGER_PATH) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def get(self, key: str) -> tuple[Completion, float | None] | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM calls WHERE key = ?", (key,)).fetchone()
        if row is None or row["status"] not in _REUSABLE:
            return None
        completion = Completion(
            text=row["text"] or "",
            status=row["status"],
            model=row["model_served"] or row["model_requested"],
            stop_reason=row["stop_reason"],
            usage=json.loads(row["usage_json"] or "{}"),
            latency_ms=row["latency_ms"] or 0.0,
            error=row["error"],
        )
        return completion, row["cost_usd"]

    def put(
        self,
        key: str,
        provider: str,
        request: Request,
        completion: Completion,
        cost: float | None,
        budget_tag: str,
        charged: float | None = None,
    ) -> None:
        charged_usd = charged if charged is not None else (cost or 0.0)
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    key, provider, request.purpose, request.model, completion.model,
                    request.effort, completion.status, completion.stop_reason, completion.text,
                    json.dumps(completion.usage), cost, charged_usd, completion.latency_ms,
                    completion.error,
                    budget_tag, datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )

    def spent(self, budget_tag: str) -> float:
        """Dollars billed under this tag so far (calls answered from the ledger cost nothing)."""
        with closing(self._connect()) as conn:
            value = conn.execute(
                "SELECT COALESCE(SUM(charged_usd), 0) FROM calls WHERE budget_tag = ?",
                (budget_tag,),
            ).fetchone()[0]
        return float(value)

    def unpriced_calls(self, budget_tag: str) -> int:
        with closing(self._connect()) as conn:
            return int(conn.execute(
                "SELECT COUNT(*) FROM calls WHERE budget_tag = ? AND cost_usd IS NULL "
                "AND usage_json != '{}'",
                (budget_tag,),
            ).fetchone()[0])


class Budget:
    """A hard spending cap, safe to share between threads.

    ``spent`` starts from what the ledger already billed under the tag, so resuming a run keeps
    counting against the same cap. Calls in flight hold their worst-case reserve until they
    settle, so parallel calls cannot jointly pass the cap either.
    """

    def __init__(self, cap_usd: float, spent_usd: float = 0.0) -> None:
        if cap_usd < 0:
            raise ValueError("The cap must be zero or more.")
        self.cap_usd = float(cap_usd)
        self.spent_usd = float(spent_usd)
        self.reserved_usd = 0.0
        self._lock = threading.Lock()

    @property
    def remaining_usd(self) -> float:
        return self.cap_usd - self.spent_usd

    def reserve(self, amount_usd: float) -> None:
        with self._lock:
            if self.spent_usd + self.reserved_usd + amount_usd > self.cap_usd + 1e-12:
                raise BudgetExceeded(
                    f"Stopped before a call that could cost up to ${amount_usd:.4f}: "
                    f"${self.spent_usd:.4f} of the ${self.cap_usd:.2f} cap is spent and "
                    f"${self.reserved_usd:.4f} is held by calls in flight."
                )
            self.reserved_usd += amount_usd

    def settle(self, reserved_usd: float, actual_usd: float) -> None:
        with self._lock:
            self.reserved_usd -= reserved_usd
            self.spent_usd += actual_usd


class NotInLedger(BudgetExceeded):
    """Raised in offline-only mode for a call that was never paid for."""


@dataclass
class CallResult:
    completion: Completion
    cost_usd: float | None
    cached: bool
    key: str


class Gateway:
    """The only path from the router to a model."""

    def __init__(
        self,
        client: ModelClient,
        ledger: Ledger,
        budget: Budget,
        budget_tag: str,
        offline_only: bool = False,
    ) -> None:
        self.client = client
        self.ledger = ledger
        self.budget = budget
        self.budget_tag = budget_tag
        # When set, a call missing from the ledger is an error instead of a request: used to
        # re-score policies over answers already paid for.
        self.offline_only = offline_only
        self.calls_made = 0
        self.calls_cached = 0
        self._count_lock = threading.Lock()

    def call(self, request: Request) -> CallResult:
        key = request.cache_key(self.client.provider)
        hit = self.ledger.get(key)
        if hit is not None:
            with self._count_lock:
                self.calls_cached += 1
            completion, cost = hit
            return CallResult(completion, cost, True, key)
        if self.offline_only:
            raise NotInLedger(
                f"Call not in the ledger and offline_only is set ({request.purpose}, "
                f"{request.model})."
            )
        reserve = worst_case_usd(request.model, len(request.system) + len(request.user)
                                 + len(json.dumps(request.json_schema or {})), request.max_tokens)
        if reserve is None:
            raise BudgetExceeded(
                f"Model '{request.model}' has no verified price, so its cost cannot be capped. "
                "Add it to LLM_ROUTER_PRICES first."
            )
        self.budget.reserve(reserve)
        try:
            completion = self.client.complete(request)
        except BaseException:
            # Nothing came back, so nothing is known to be billed.
            self.budget.settle(reserve, 0.0)
            raise
        cost = cost_usd(completion.model, completion.usage)
        # A served model with no price (an unexpected fallback) is charged at the reserve, so
        # the cap still holds.
        charged = cost if cost is not None else reserve
        self.budget.settle(reserve, charged)
        self.ledger.put(key, self.client.provider, request, completion, cost, self.budget_tag,
                        charged=charged)
        with self._count_lock:
            self.calls_made += 1
        return CallResult(completion, cost, False, key)
