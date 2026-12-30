"""Run every policy over the golden set, grade every answer, store every row."""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import asdict
from typing import Any

from .clients.base import ClientUnavailable
from .golden import GoldenItem, key_fact_coverage
from .judge import Grade, LLMJudge
from .ledger import BudgetExceeded
from .policies import Context, Policy
from .report import summarize
from .store import Store

# Answer statuses with no text worth grading: scored 0 without asking the judge.
_NO_ANSWER = ("refused", "error")


def git_sha() -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return (completed.stdout.strip() or None) if completed.returncode == 0 else None


def evaluate(item: GoldenItem, policy: Policy, ctx: Context, judge: LLMJudge) -> dict[str, Any]:
    decision = policy.route(item, ctx)
    if decision.status in _NO_ANSWER:
        grade = Grade(status="no_answer", reason=f"The answering call ended '{decision.status}'.")
    else:
        grade = judge.grade(item, decision.answer)
    return {
        "policy": policy.name,
        "item_id": item.id,
        "qtype": item.type,
        "difficulty": item.difficulty,
        "route": decision.route,
        "answered_by": decision.answered_by,
        "status": decision.status,
        "answer": decision.answer,
        "score": grade.score,
        "verdict": grade.verdict,
        "grade": grade.to_json(),
        "key_facts": key_fact_coverage(item.key_facts, decision.answer)
        if not item.should_decline else None,
        "cost_usd": decision.cost_usd,
        "judge_cost_usd": grade.cost_usd,
        "latency_ms": decision.latency_ms,
        "calls": [asdict(call) for call in decision.calls],
        "notes": decision.notes,
    }


def run_evaluation(
    *,
    items: list[GoldenItem],
    policies: list[Policy],
    ctx: Context,
    judge: LLMJudge,
    store: Store,
    run_id: str,
    workers: int = 4,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Evaluate every (policy, question) pair not yet stored for this run.

    Questions run in parallel; the policies for one question run in order, so the cheap
    answer the first policy paid for is reused from the ledger by the next. Stops cleanly on
    the spending cap or an unusable client; finished rows stay stored and the run resumes.
    """
    done = store.done_keys(run_id)
    todo = [item for item in items if any((p.name, item.id) not in done for p in policies)]
    started = time.perf_counter()
    stop = threading.Event()
    finished = 0
    lock = threading.Lock()

    def work(item: GoldenItem) -> None:
        nonlocal finished
        for policy in policies:
            if stop.is_set():
                return
            if (policy.name, item.id) in done:
                continue
            store.add_result(run_id, evaluate(item, policy, ctx, judge))
        with lock:
            finished += 1
            if progress:
                progress(f"{finished}/{len(todo)} questions done "
                         f"(spent ${ctx.gateway.budget.spent_usd:.4f})")

    status, note = "done", None
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(work, item) for item in todo]
        wait(futures, return_when=FIRST_EXCEPTION)
        for future in futures:
            error = future.exception() if future.done() else None
            if error is None:
                continue
            stop.set()
            if isinstance(error, BudgetExceeded):
                status, note = "capped", str(error)
            elif isinstance(error, ClientUnavailable):
                status, note = "failed", str(error)
            else:
                status, note = "failed", f"{type(error).__name__}: {error}"
            break
        if stop.is_set():
            for future in futures:
                future.cancel()
    rows = store.results(run_id)
    complete = len(rows) == len(items) * len(policies)
    retryable = store.retryable_count(run_id)
    if status == "done" and (not complete or retryable):
        status = "partial"
        if retryable:
            note = (f"{retryable} row(s) hit a transient error (answer or judge); resume the "
                    "run to retry only those calls.")
    summary = summarize(rows, [p.name for p in policies]) if rows else None
    store.finish_run(run_id, status=status, summary=summary,
                     spent_usd=ctx.gateway.budget.spent_usd,
                     duration_s=time.perf_counter() - started, note=note)
    return {"status": status, "note": note, "rows": len(rows), "summary": summary}
