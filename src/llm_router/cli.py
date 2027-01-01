"""llm-router command line: validate, estimate, run, report, gate, baseline, train, dashboard."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .classifier import DEFAULT_CLASSIFIER_PATH, fit, ids_fingerprint, leave_one_out
from .clients import ClientUnavailable, make_client
from .config import DEFAULT_MODELS_PATH, DEFAULT_POLICY_DIR, load_profile
from .gate import (
    DEFAULT_BASELINE_PATH,
    DEFAULT_GATE_PATH,
    evaluate_gate,
    gate_report,
    load_baseline,
    load_gate_config,
    make_baseline,
)
from .golden import (
    DEFAULT_GOLDEN_PATH,
    DEFAULT_HANDBOOK_PATH,
    DEFAULT_SPLIT_PATH,
    golden_hash,
    load_golden,
    load_split,
    make_split,
    select,
)
from .judge import JUDGE_PROMPT_VERSION, LLMJudge
from .ledger import DEFAULT_LEDGER_PATH, Budget, Gateway, Ledger
from .policies import POLICY_NAMES, Context, build_policies
from .pricing import PRICES_CHECKED_ON, PRICES_SOURCE, prices
from .prompts import load_handbook, prompt_version
from .report import markdown_table, pareto, slice_table
from .runner import git_sha, run_evaluation
from .store import DEFAULT_DB_PATH, Store

DEFAULT_POLICIES = ",".join(POLICY_NAMES)


SECRET_ENV_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_COMPAT_API_KEY", "OPENAI_COMPAT_BASE_URL")


def load_windows_user_env(keys: tuple[str, ...] = SECRET_ENV_KEYS) -> None:
    """Copy missing keys from the Windows user environment (HKCU\\Environment) into this
    process. A process started through WMI does not inherit the caller's environment, so a
    key set as a user variable would otherwise be invisible. Values are never printed."""
    if sys.platform != "win32":
        return
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as handle:
            for key in keys:
                if key in os.environ:
                    continue
                try:
                    value, _ = winreg.QueryValueEx(handle, key)
                except FileNotFoundError:
                    continue
                if value:
                    os.environ[key] = str(value)
    except OSError:
        return


def load_dotenv(path: Path = Path(".env")) -> None:
    """Read KEY=VALUE lines into the process environment without overriding what is already
    set (a Windows user environment variable wins). Values are never printed."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


def _items_for(args: argparse.Namespace):
    items = load_golden(Path(args.golden))
    split = load_split(Path(args.split_file))
    chosen = select(items, split, args.split)
    per_type = getattr(args, "per_type", None)
    if per_type:
        # The first N of each question type, in file order, so a small run covers every type.
        counts: dict[str, int] = {}
        picked = []
        for item in chosen:
            if counts.get(item.type, 0) < per_type:
                counts[item.type] = counts.get(item.type, 0) + 1
                picked.append(item)
        chosen = picked
    if getattr(args, "limit", None):
        chosen = chosen[: args.limit]
    return items, chosen


# --- estimate ------------------------------------------------------------------------------

# Assumed tokens per call, for the estimate only. Thinking is billed as output, so output
# assumptions include it. Real costs are always computed from returned usage.
# Measured on the 8-question smoke run of 2027-01-01 (thinking included): answers ~150 output
# tokens, self-checks ~110, judge calls ~105. The values below are about double that, as margin.
ESTIMATE = {
    "answer": {"output": 300},
    "self_check": {"output": 250},
    "judge": {"input": 450, "output": 250},
}
_CHARS_PER_TOKEN = 3.5


def estimate_cost(profile, n_items: int, policies: list[str], handbook: str) -> dict[str, Any]:
    """Expected and worst-case cost of one run, from assumed token counts.

    Counts distinct calls: each question is answered once per tier that any policy uses,
    self-checked once if the cascade runs, and each distinct answer is judged once.
    """
    table = prices()
    system_tokens = int((len(handbook) + 1800) / _CHARS_PER_TOKEN)
    lines, total = [], 0.0
    tiers_used = set()
    for name in policies:
        if name == "always-cheap":
            tiers_used.add("cheap")
        elif name == "always-strong-low":
            tiers_used.add("strong_low")
        else:
            tiers_used |= {"cheap", "strong"}
    n_answers = 0
    for tier_name in sorted(tiers_used):
        tier = profile.tiers[tier_name]
        price = table[tier.model]
        # First call writes the cached handbook, the rest read it.
        input_cost = (system_tokens * price.cache_write
                      + (n_items - 1) * system_tokens * price.cache_read
                      + n_items * 60 * price.input) / 1e6
        output_cost = n_items * ESTIMATE["answer"]["output"] * price.output / 1e6
        cost = input_cost + output_cost
        n_answers += n_items
        lines.append((f"answers, {tier_name} ({tier.model}, effort {tier.effort})", n_items, cost))
        total += cost
    if "cascade" in policies:
        tier = profile.tiers["self_check"]
        price = table[tier.model]
        cost = (system_tokens * price.cache_write + (n_items - 1) * system_tokens
                * price.cache_read + n_items * 400 * price.input
                + n_items * ESTIMATE["self_check"]["output"] * price.output) / 1e6
        lines.append((f"self-checks ({tier.model}, effort {tier.effort})", n_items, cost))
        total += cost
    judge = profile.tiers["judge"]
    price = table[judge.model]
    cost = n_answers * (ESTIMATE["judge"]["input"] * price.input
                        + ESTIMATE["judge"]["output"] * price.output) / 1e6
    lines.append((f"judge ({judge.model}, effort {judge.effort}), at most", n_answers, cost))
    total += cost
    return {"lines": lines, "total": total}


def cmd_estimate(args: argparse.Namespace) -> int:
    profile = load_profile(args.profile, Path(args.models))
    _, chosen = _items_for(args)
    policies = [p.strip() for p in args.policies.split(",") if p.strip()]
    estimate = estimate_cost(profile, len(chosen), policies, load_handbook(Path(args.handbook)))
    print(f"Estimate for {len(chosen)} questions ({args.split}), profile '{args.profile}'")
    print(f"Prices checked {PRICES_CHECKED_ON}: {PRICES_SOURCE}")
    for label, count, cost in estimate["lines"]:
        print(f"  {label:<62} {count:>4} calls  ${cost:.3f}")
    print(f"  {'expected total':<62} {'':>10}  ${estimate['total']:.3f}")
    print(f"Assumes ~{ESTIMATE['answer']['output']} output tokens per answer (thinking included), "
          f"~{ESTIMATE['self_check']['output']} per self-check and "
          f"~{ESTIMATE['judge']['output']} per judge call,")
    print("about double what the smoke run measured. The hard cap, not this estimate, limits what "
          "a run can spend.")
    return 0


# --- run -----------------------------------------------------------------------------------

def cmd_run(args: argparse.Namespace) -> int:
    load_windows_user_env()
    load_dotenv()
    profile = load_profile(args.profile, Path(args.models))
    simulated = profile.provider == "fake"
    if not simulated and not args.allow_paid:
        print("This profile makes paid API calls. Re-run with --allow-paid and a --cap "
              "(in USD) once the estimate has been approved.", file=sys.stderr)
        return 2
    store = Store(Path(args.db))
    ledger = Ledger(Path(args.ledger))
    if args.resume:
        run = store.get_run(args.resume)
        if run["profile"] != profile.name:
            print(f"Run {run['run_id']} used profile '{run['profile']}'.", file=sys.stderr)
            return 2
        # A resumed run keeps the questions, split and policies it started with.
        stored = run["config"]
        args.split = run["split"]
        args.limit = stored.get("limit")
        args.per_type = stored.get("per_type")
        args.policies = ",".join(stored.get("policies", {})) or args.policies
    elif not simulated and args.cap is None:
        print("A paid run needs a hard spending cap: pass --cap <USD>.", file=sys.stderr)
        return 2
    items, chosen = _items_for(args)
    policies = build_policies([p.strip() for p in args.policies.split(",") if p.strip()],
                              Path(args.policy_dir))
    if args.resume:
        run_id, cap = run["run_id"], float(args.cap if args.cap is not None else run["cap_usd"])
        if run["golden_hash"] != golden_hash(items) or len(chosen) != run["n_items"]:
            print("The golden set changed since this run started; start a new run.",
                  file=sys.stderr)
            return 2
    else:
        cap = float(args.cap if args.cap is not None else 1e9)
        config = {
            "profile": profile.describe(),
            "policies": {p.name: p.describe() for p in policies},
            "prompt_version": prompt_version(),
            "judge_prompt_version": JUDGE_PROMPT_VERSION,
            "prices_checked_on": PRICES_CHECKED_ON,
            "limit": args.limit,
            "per_type": args.per_type,
            "question_ids": [item.id for item in chosen],
            "workers": args.workers,
        }
        run_id = store.create_run(
            label=args.label, profile=profile.name, split=args.split, simulated=simulated,
            git_sha=git_sha(), golden_hash=golden_hash(items), n_items=len(chosen),
            config=config, cap_usd=cap,
        )
    # Loading an API SDK can take minutes on a slow disk; say so, so an empty log can't hide it.
    print(f"Run {run_id}: loading the '{profile.provider}' client...", flush=True)
    try:
        client = make_client(profile.provider, items)
    except ClientUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    budget = Budget(cap, ledger.spent(run_id))
    gateway = Gateway(client, ledger, budget, budget_tag=run_id)
    ctx = Context(gateway, profile, load_handbook(Path(args.handbook)))
    judge_tier = profile.tiers["judge"]
    judge = LLMJudge(gateway, judge_tier.model, judge_tier.effort, judge_tier.max_tokens)
    print(f"Run {run_id}: {len(chosen)} questions ({args.split}) x {len(policies)} policies, "
          f"profile '{profile.name}', "
          + ("simulated: no API calls, no cap" if simulated else f"hard cap ${cap:.2f}"),
          flush=True)
    outcome = run_evaluation(
        items=chosen, policies=policies, ctx=ctx, judge=judge, store=store, run_id=run_id,
        workers=args.workers, progress=None if args.quiet else lambda m: print(m, flush=True),
    )
    print(f"Run {run_id} {outcome['status']}: {outcome['rows']} rows, "
          f"{gateway.calls_made} calls made, {gateway.calls_cached} reused from the ledger, "
          + (f"${budget.spent_usd:.4f} simulated dollars." if simulated
             else f"${budget.spent_usd:.4f} spent of the ${cap:.2f} cap."), flush=True)
    if outcome["note"]:
        print(f"note: {outcome['note']}", flush=True)
    if outcome["status"] in ("capped", "failed", "partial"):
        print(f"Resume with: llm-router run --resume {run_id} --profile {args.profile} "
              f"--split {args.split}" + (" --allow-paid" if not simulated else ""), flush=True)
    if outcome["summary"] and not args.quiet:
        print()
        print(markdown_table(outcome["summary"]))
    return 0 if outcome["status"] == "done" else 1


# --- report / gate / baseline --------------------------------------------------------------

def _pick_run(store: Store, run_id: str | None, label: str | None) -> dict[str, Any]:
    return store.get_run(run_id) if run_id else store.latest_run(label)


def render_report(run: dict[str, Any]) -> str:
    summary = run["summary"]
    out = [
        f"# Run {run['run_id']}" + (f" ({run['label']})" if run["label"] else ""),
        "",
        f"- Profile: `{run['profile']}`" + (" - **simulated with the fake client: these numbers "
                                            "are not measurements of real models**"
                                            if run["simulated"] else ""),
        f"- Split: `{run['split']}`, {run['n_items']} questions, status `{run['status']}`",
        (f"- Simulated spend: ${run['spent_usd'] or 0:.4f} (fake prices = real list prices)"
         if run["simulated"] else
         f"- Spent: ${run['spent_usd'] or 0:.4f} of a ${run['cap_usd'] or 0:.2f} hard cap "
         "(answers, self-checks and judge)"),
        f"- Prices checked: {run['config'].get('prices_checked_on')}",
        f"- Git: `{run['git_sha']}`, golden set `{run['golden_hash']}`",
        "",
        "## Policies",
        "",
        markdown_table(summary),
        "Cost is the routing cost only (answers and self-checks), not the judge. "
        "Latency is the sum of each policy's sequential calls.",
        "",
        f"Not beaten on both quality and cost by another policy: {', '.join(pareto(summary))}",
        "",
        "## Quality by question type",
        "",
        slice_table(summary, "qtype"),
        "## Quality by difficulty",
        "",
        slice_table(summary, "difficulty"),
    ]
    return "\n".join(out)


def cmd_report(args: argparse.Namespace) -> int:
    store = Store(Path(args.db))
    if args.list:
        for run in store.list_runs():
            print(f"{run['run_id']}  {run['status']:<8} {run['profile']:<7} {run['split']:<8} "
                  f"n={run['n_items']:<3} ${run['spent_usd'] or 0:.4f}  {run['label']}")
        return 0
    run = _pick_run(store, args.run, args.label)
    if not run["summary"]:
        print("That run has no results yet.", file=sys.stderr)
        return 1
    text = render_report(run)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        print(text)
    if args.json:
        Path(args.json).write_text(json.dumps(run["summary"], indent=2), encoding="utf-8")
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    store = Store(Path(args.db))
    run = _pick_run(store, args.run, args.label)
    config = load_gate_config(Path(args.config))
    baseline = None if args.no_baseline else (
        load_baseline(Path(args.baseline)) if Path(args.baseline).is_file() else None
    )
    gate = evaluate_gate(run, config, baseline)
    report = gate_report(gate, run)
    print(report)
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as handle:
            handle.write(report + "\n")
    return 0 if gate["passed"] else 1


def cmd_baseline(args: argparse.Namespace) -> int:
    store = Store(Path(args.db))
    run = _pick_run(store, args.run, args.label)
    if run["status"] != "done":
        print(f"Run {run['run_id']} is '{run['status']}', not done.", file=sys.stderr)
        return 1
    Path(args.output).write_text(json.dumps(make_baseline(run), indent=2) + "\n",
                                 encoding="utf-8")
    print(f"Wrote {args.output} from run {run['run_id']}")
    return 0


# --- validate / train / dashboard ----------------------------------------------------------

def cmd_validate(args: argparse.Namespace) -> int:
    items = load_golden(Path(args.golden))
    split = load_split(Path(args.split_file))
    problems = []
    if split != make_split(items):
        problems.append("data/split.json does not match the split rule; regenerate it only "
                        "if the golden set changed on purpose.")
    counts: dict[str, int] = {}
    for item in items:
        key = f"{item.type}/{split.get(item.id, '?')}"
        counts[key] = counts.get(key, 0) + 1
    print(f"{len(items)} questions, golden hash {golden_hash(items)}")
    for key in sorted(counts):
        print(f"  {key:<22} {counts[key]}")
    for problem in problems:
        print(f"problem: {problem}")
    return 1 if problems else 0


def cmd_train(args: argparse.Namespace) -> int:
    items, _ = _items_for(argparse.Namespace(**{**vars(args), "split": "dev", "limit": None}))
    dev = select(items, load_split(Path(args.split_file)), "dev")
    if args.target == "difficulty":
        labels = {i.id: int(i.difficulty == "hard") for i in dev}
        source = "author difficulty labels (hard = 1)"
    else:
        store = Store(Path(args.db))
        run = _pick_run(store, args.run, args.label)
        if run["split"] != "dev":
            print("Train cheap_fails only from a dev run.", file=sys.stderr)
            return 1
        rows = [r for r in store.results(run["run_id"]) if r["policy"] == "always-cheap"]
        labels = {r["item_id"]: int((r["score"] or 0.0) < 1.0) for r in rows}
        source = f"cheap-tier failures in run {run['run_id']}"
    dev = [i for i in dev if i.id in labels]
    questions = [i.question for i in dev]
    y = [labels[i.id] for i in dev]
    if len(set(y)) < 2:
        print("Both classes are needed to train.", file=sys.stderr)
        return 1
    loo = leave_one_out(questions, y, steps=args.steps)
    print(f"Leave-one-out on {len(dev)} dev questions, target {args.target} ({sum(y)} positive):")
    print("  threshold  sent-to-strong  positives caught  negatives sent")
    for threshold in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7):
        sent = [p >= threshold for p in loo]
        caught = sum(1 for s, label in zip(sent, y, strict=True) if s and label)
        wasted = sum(1 for s, label in zip(sent, y, strict=True) if s and not label)
        print(f"  {threshold:>9.1f}  {sum(sent) / len(sent):>14.0%}  "
              f"{caught:>7}/{sum(y):<8}  {wasted:>5}/{len(y) - sum(y)}")
    model = fit(questions, y, steps=args.steps)
    model.threshold = args.threshold
    model.target = args.target
    model.trained_on = {"split": "dev", "n": len(dev), "positives": sum(y), "source": source,
                        "ids_fingerprint": ids_fingerprint([i.id for i in dev])}
    model.save(Path(args.output))
    print(f"Saved {args.output} with threshold {args.threshold}")
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    import subprocess

    script = Path(__file__).with_name("dashboard.py")
    return subprocess.call([sys.executable, "-m", "streamlit", "run", str(script), "--",
                            "--db", args.db])


# --- parser --------------------------------------------------------------------------------

def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--golden", default=str(DEFAULT_GOLDEN_PATH))
    parser.add_argument("--split-file", default=str(DEFAULT_SPLIT_PATH))
    parser.add_argument("--handbook", default=str(DEFAULT_HANDBOOK_PATH))
    parser.add_argument("--models", default=str(DEFAULT_MODELS_PATH))
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="llm-router", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("validate", help="check the golden set and the split")
    _common(p)
    p.set_defaults(func=cmd_validate)

    for name, func, helptext in (("estimate", cmd_estimate, "estimate one run's cost"),
                                 ("run", cmd_run, "run the policies over a split")):
        p = sub.add_parser(name, help=helptext)
        _common(p)
        p.add_argument("--profile", default="fake", help="fake (offline) or claude (paid)")
        p.add_argument("--split", default="dev", choices=["dev", "heldout", "all"])
        p.add_argument("--policies", default=DEFAULT_POLICIES)
        p.add_argument("--limit", type=int, default=None, help="only the first N questions")
        p.add_argument("--per-type", type=int, default=None,
                       help="only the first N questions of each type")
        p.set_defaults(func=func)
        if name == "run":
            p.add_argument("--cap", type=float, default=None, help="hard spending cap in USD")
            p.add_argument("--allow-paid", action="store_true")
            p.add_argument("--label", default="")
            p.add_argument("--resume", default=None, metavar="RUN_ID")
            p.add_argument("--workers", type=int, default=4)
            p.add_argument("--ledger", default=str(DEFAULT_LEDGER_PATH))
            p.add_argument("--policy-dir", default=str(DEFAULT_POLICY_DIR))
            p.add_argument("--quiet", action="store_true")

    p = sub.add_parser("report", help="show a stored run")
    _common(p)
    p.add_argument("--run", default=None)
    p.add_argument("--label", default=None)
    p.add_argument("--list", action="store_true")
    p.add_argument("--output", default=None, help="write the Markdown report to a file")
    p.add_argument("--json", default=None, help="also write the summary as JSON")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("gate", help="pass or fail a run against config/gate.toml")
    _common(p)
    p.add_argument("--run", default=None)
    p.add_argument("--label", default=None)
    p.add_argument("--config", default=str(DEFAULT_GATE_PATH))
    p.add_argument("--baseline", default=str(DEFAULT_BASELINE_PATH))
    p.add_argument("--no-baseline", action="store_true")
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser("baseline", help="write a run's numbers as the gate's baseline")
    _common(p)
    p.add_argument("--run", default=None)
    p.add_argument("--label", default=None)
    p.add_argument("--output", default=str(DEFAULT_BASELINE_PATH))
    p.set_defaults(func=cmd_baseline)

    p = sub.add_parser("train", help="fit the difficulty classifier on the dev split")
    _common(p)
    p.add_argument("--target", choices=["difficulty", "cheap_fails"], default="difficulty")
    p.add_argument("--run", default=None, help="dev run for --target cheap_fails")
    p.add_argument("--label", default=None)
    p.add_argument("--threshold", type=float, default=0.5)
    p.add_argument("--steps", type=int, default=1500)
    p.add_argument("--output", default=str(DEFAULT_CLASSIFIER_PATH))
    p.set_defaults(func=cmd_train)

    p = sub.add_parser("dashboard", help="open the Streamlit comparison view")
    p.add_argument("--db", default=str(DEFAULT_DB_PATH))
    p.set_defaults(func=cmd_dashboard)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
