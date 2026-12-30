"""SQLite run store: one row per run, one row per (policy, question) in each run.

Adapted from rageval/store.py (rag-evaluation-dashboard, MIT). Each row keeps the answer, the
route taken, every call behind it (model, tokens, cost, latency, whether it came from the
ledger) and the judge's grade, so any number in a report traces back to its question.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(".llm-router") / "runs.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id       TEXT PRIMARY KEY,
    created_at   TEXT NOT NULL,
    label        TEXT NOT NULL DEFAULT '',
    profile      TEXT NOT NULL,
    split        TEXT NOT NULL,
    simulated    INTEGER NOT NULL,
    git_sha      TEXT,
    golden_hash  TEXT NOT NULL,
    n_items      INTEGER NOT NULL,
    config_json  TEXT NOT NULL,
    summary_json TEXT,
    status       TEXT NOT NULL DEFAULT 'running',
    cap_usd      REAL,
    spent_usd    REAL,
    duration_s   REAL,
    note         TEXT
);
CREATE TABLE IF NOT EXISTS results (
    run_id         TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    policy         TEXT NOT NULL,
    item_id        TEXT NOT NULL,
    qtype          TEXT NOT NULL,
    difficulty     TEXT NOT NULL,
    route          TEXT NOT NULL,
    answered_by    TEXT NOT NULL,
    status         TEXT NOT NULL,
    answer         TEXT,
    score          REAL,
    verdict        TEXT,
    grade_json     TEXT,
    key_facts      REAL,
    cost_usd       REAL,
    judge_cost_usd REAL,
    latency_ms     REAL,
    calls_json     TEXT,
    notes_json     TEXT,
    PRIMARY KEY (run_id, policy, item_id)
);
"""

_JSON = {"config_json": "config", "summary_json": "summary", "grade_json": "grade",
         "calls_json": "calls", "notes_json": "notes"}


def _decode(row: sqlite3.Row) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in row.keys():
        value = row[key]
        if key in _JSON:
            out[_JSON[key]] = json.loads(value) if value else None
        elif key == "simulated":
            out[key] = bool(value)
        else:
            out[key] = value
    return out


def _retryable(row: sqlite3.Row) -> bool:
    if row["status"] == "error":
        return True
    grade = json.loads(row["grade_json"]) if row["grade_json"] else {}
    return (grade or {}).get("status") == "error"


class Store:
    def __init__(self, path: Path = DEFAULT_DB_PATH) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def create_run(self, *, label: str, profile: str, split: str, simulated: bool,
                   git_sha: str | None, golden_hash: str, n_items: int,
                   config: dict[str, Any], cap_usd: float) -> str:
        run_id = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO runs (run_id, created_at, label, profile, split, simulated, git_sha,"
                " golden_hash, n_items, config_json, cap_usd) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, datetime.now(UTC).isoformat(timespec="seconds"), label, profile, split,
                 int(simulated), git_sha, golden_hash, n_items, json.dumps(config), cap_usd),
            )
        return run_id

    def add_result(self, run_id: str, row: dict[str, Any]) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO results VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id, row["policy"], row["item_id"], row["qtype"], row["difficulty"],
                    row["route"], row["answered_by"], row["status"], row.get("answer"),
                    row.get("score"), row.get("verdict"), json.dumps(row.get("grade")),
                    row.get("key_facts"), row.get("cost_usd"), row.get("judge_cost_usd"),
                    row.get("latency_ms"), json.dumps(row.get("calls", [])),
                    json.dumps(row.get("notes", {})),
                ),
            )

    def done_keys(self, run_id: str) -> set[tuple[str, str]]:
        """Rows that are final. A row whose answer or grade failed with a transient error
        (rate limit, dropped connection) is not final: a resume evaluates it again, and the
        ledger re-sends only the failed call."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT policy, item_id, status, grade_json FROM results WHERE run_id = ?",
                (run_id,),
            ).fetchall()
        return {(r["policy"], r["item_id"]) for r in rows if not _retryable(r)}

    def retryable_count(self, run_id: str) -> int:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT status, grade_json FROM results WHERE run_id = ?", (run_id,)
            ).fetchall()
        return sum(1 for r in rows if _retryable(r))

    def finish_run(self, run_id: str, *, status: str, summary: dict[str, Any] | None,
                   spent_usd: float, duration_s: float, note: str | None = None) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE runs SET status=?, summary_json=?, spent_usd=?, "
                "duration_s=COALESCE(duration_s, 0) + ?, note=? WHERE run_id=?",
                (status, json.dumps(summary) if summary is not None else None, spent_usd,
                 duration_s, note, run_id),
            )

    def get_run(self, run_id: str) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"No run '{run_id}' in {self.path}.")
        return _decode(row)

    def latest_run(self, label: str | None = None) -> dict[str, Any]:
        query, args = "SELECT * FROM runs", ()
        if label:
            query, args = query + " WHERE label = ?", (label,)
        with closing(self._connect()) as conn:
            row = conn.execute(query + " ORDER BY rowid DESC LIMIT 1", args).fetchone()
        if row is None:
            raise KeyError("No runs stored yet." if not label else f"No run labelled '{label}'.")
        return _decode(row)

    def list_runs(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM runs ORDER BY rowid DESC").fetchall()
        return [_decode(row) for row in rows]

    def results(self, run_id: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM results WHERE run_id = ? ORDER BY policy, item_id", (run_id,)
            ).fetchall()
        return [_decode(row) for row in rows]
