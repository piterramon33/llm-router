# llm-router

*[Leer en español](README.es.md)*

Send each question to the cheapest model that can answer it well, and pay for a stronger
model only when needed. Then **measure** what that saves and what it costs in quality,
compared with always using the strong model.

This is for an engineer deciding how to serve an LLM app. For each routing policy it reports
quality, cost per question, latency and the share of questions sent to each model, side by
side with two reference points: *always cheap* and *always strong*.

> **Status:** built, tested offline with a simulated client, and measured with real models
> on 2027-01-01/02 (total paid spend $1.16: smoke $0.115, dev $0.594, held-out $0.453).
> **Result:** on this handbook Haiku 5.5 alone passed 29 of 32 held-out questions, against 31
> for always-Sonnet, at 7% of the cost. The best router, the cascade, passed 30 at 26% of the cost.
> Routing buys little here; see [Measured (Claude)](#measured-claude-dev-and-held-out). The
> simulated tables further down are labelled as simulated.

## The problem

A strong model costs about 20 times more per token than a cheap one (Claude Sonnet 5.6 vs
Claude Haiku 5.5). Most questions in a support app are lookups that the cheap model answers
fine; a few need multi-step reasoning. A router can save most of the bill if it can tell the
two apart, and lose quality if it can't. There are also simpler options: for example, the
strong model at lower effort. The only way to choose is to measure all of them on the same
questions.

## What is in the box

| Part | What it does |
|---|---|
| Golden set (`data/golden.jsonl`) | 80 questions about a **fictional** SaaS billing handbook (`data/handbook.md`), written before any router was tuned. Sliced by type (24 lookup, 20 reasoning, 20 multi-step, 16 refusal) and by difficulty. |
| Fixed split (`data/split.json`) | 48 dev / 32 held-out, stratified by type, from a salted hash of each id. Policies are tuned on dev only; held-out is run once, after their configs are frozen in a commit. |
| Policies | `always-cheap`, `always-strong`, `always-strong-low` (reference points); `heuristic` (keyword and number rules); `classifier` (a small offline logistic regression on question features, trained on dev); `cascade` (the cheap model answers, the cheap model checks its own draft against the handbook, and the question goes to the strong model only when the check says *escalate*). |
| Judge | Claude Opus 5.6 grades each answer *pass / partial / fail* against a reference answer. It is neither model under test. A free key-fact check runs alongside it. |
| Spending cap | Every call reserves its worst-case cost first, and the run stops **before** any call that could pass the cap. |
| Call ledger | Every model call is stored in SQLite by a hash of the full request. Policies share answers (the cheap answer is paid once), and a stopped run resumes without paying twice. |
| Run store | Each run keeps its config, git commit, golden-set hash, and per question: route, model, tokens, cost, latency, answer and grade. |
| Report, dashboard, gate | A Markdown report, a Streamlit cost-quality chart, and a CI regression gate with floors, ceilings and a committed baseline. |

## Architecture

```mermaid
flowchart LR
    G[Golden set<br/>80 questions<br/>dev / held-out] --> R[Runner]
    P[Policies<br/>heuristic · classifier · cascade<br/>+ always-cheap / always-strong] --> R
    R -->|each policy routes<br/>each question| GW[Gateway]
    GW -->|hit| L[(Call ledger<br/>SQLite)]
    GW -->|miss: reserve worst case| B{Hard cap}
    B -->|under cap| C[Model client<br/>Anthropic · OpenAI-compatible · fake]
    B -->|would exceed| X[Stop cleanly,<br/>resumable]
    C --> L
    R --> J[Judge<br/>Opus 5.6]
    J --> GW
    R --> S[(Run store<br/>SQLite)]
    S --> REP[Report]
    S --> D[Dashboard<br/>cost vs quality]
    S --> GATE[CI gate<br/>vs baseline]
```

## How to run it locally (offline, no account needed)

Windows PowerShell, Python 3.11 or newer. Everything here uses the simulated client: no
network, no keys, no cost.

```powershell
git clone https://github.com/piterramon33/llm-router.git
```

```powershell
cd llm-router
```

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,dashboard]"
```

```powershell
.\.venv\Scripts\llm-router.exe validate
```

```powershell
.\.venv\Scripts\llm-router.exe run --profile fake --split dev --label sim-dev
```

```powershell
.\.venv\Scripts\llm-router.exe report --label sim-dev
```

```powershell
.\.venv\Scripts\llm-router.exe gate --label sim-dev
```

```powershell
.\.venv\Scripts\llm-router.exe dashboard
```

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Other commands: `estimate` (cost of a run, before running it), `train` (refit the classifier
on dev), `baseline` (write a run's numbers as the gate's baseline), `report --list`.

### Running against Claude (paid)

1. Install the Claude extra: `.\.venv\Scripts\python.exe -m pip install -e ".[claude]"`.
2. Credentials: `ANTHROPIC_API_KEY` as a Windows user environment variable, or in `.env`
   (copy `.env.example`). The key is read into the process only: never printed, logged or
   stored.
3. Estimate first: `.\.venv\Scripts\llm-router.exe estimate --profile claude --split dev`.
4. Start it detached, with a hard cap in USD, so it survives a closed terminal:
   `.\scripts\run-eval.ps1 -Split dev -PerType 2 -Cap 1 -Workers 1 -Label smoke`.
   If it stops early, re-run with `-Resume <run id>`. Calls already paid for are reused.

`run --profile claude` refuses to start without `--allow-paid` and an explicit `--cap`.

## Results

### Simulated (offline fake client): how the tool works, not how real models perform

The fake client answers from the golden set with a fixed, **invented** chance of being right.
For example, the cheap tier answers 95% of easy questions correctly and 35% of hard ones; the
strong tier answers 98% and 86%. It also has a penalty for multi-step questions and a
self-check that catches 80% of wrong drafts. Token counts and latencies are simulated too.
It is priced at the real list prices, so the *ratios* are realistic, but the quality
numbers are only as good as these invented settings. Dev split, 48 questions:

| Policy | Quality | Cost per question | Cost vs always-strong | Quality vs always-strong | Latency p50 / p95 | Sent to strong |
|---|---|---|---|---|---|---|
| always-cheap | 70.8% | $0.00010 | 3% | −18.8 pts | 1.0 s / 1.1 s | 0% |
| always-strong | 89.6% | $0.00370 | 100% | — | 5.3 s / 5.5 s | 100% |
| always-strong-low | 83.3% | $0.00178 | 48% | −6.2 pts | 3.2 s / 3.4 s | 100% |
| heuristic | 81.2% | $0.00169 | 46% | −8.3 pts | 1.0 s / 5.5 s | 44% |
| classifier | 77.1% | $0.00116 | 31% | −12.5 pts | 1.0 s / 5.4 s | 29% |
| cascade | 89.6% | $0.00115 | 31% | +0.0 pts | 1.7 s / 7.1 s | 27% |

In the simulation, the cascade matches always-strong for 31% of the cost. Its slowest
questions are slower, because they pay for a draft, a check and a strong answer in a row.
That outcome follows mostly from the invented self-check accuracy. **Whether a real Haiku
self-check is that good is exactly what the paid run has to measure.**

### Measured (Claude): dev and held-out

**Smoke test (2027-01-01).** 8 questions, 2 per type, to check the pipeline end to end. It cost
**$0.115** against a $1 cap: 56 calls, all ok, no refusals, every answer from the model
requested, and the cached handbook read from the cache on every call.

**Dev run (2027-01-01, run `20270101-211739-f96c69`).** All 48 dev questions. It cost
**$0.594** against a $2.50 cap (the 8 smoke questions were reused from the call ledger for free).
Passing answers out of 48, scored by the Opus judge:

| Policy | Pass | Cost per question | Cost vs always-strong | Sent to strong |
|---|---|---|---|---|
| always-cheap (Haiku 5.5) | 47 / 48 | $0.00014 | 5% | 0% |
| always-strong (Sonnet 5.6) | 47 / 48 | $0.00267 | 100% | 100% |
| always-strong-low (Sonnet 5.6, low effort) | 48 / 48 | $0.00200 | 75% | 100% |
| heuristic | 47 / 48 | $0.00139 | 52% | 44% |
| classifier | 47 / 48 | $0.00101 | 38% | 29% |
| cascade | 47 / 48 | $0.00066 | 25% | 10% |

What it shows:

- **On this handbook the cheap tier is already at the ceiling.** Haiku passed 47 of 48,
  including all 10 questions labelled hard. Every gap in the table is at most one question,
  which is noise at n = 48.
- **So on dev, always-cheap beats every router**: the same pass count at 5% of the cost of
  always-strong, against 25–52% for the routers. Routing paid for strong-tier calls that did
  not change a single verdict.
- The one cheap miss is `rf-05`, a question the handbook does not answer: Haiku stated a policy
  instead of saying the handbook is silent. Every router sent it to the cheap tier, so all four
  share that one miss. The cascade escalated 5 questions that did not need it and kept this one.
- Sonnet's one partial (`rf-09`) is also a refusal-type question, and Sonnet at low effort passed it.
  Both misses are refusal questions, so the refusal rubric is where the tiers differ at all.
- Latency is not comparable across rows: the 8 smoke questions ran on 1 worker, the rest on 4,
  on a heavily loaded machine.

**No tuning.** The plan was to tune the heuristic threshold and the classifier on dev. With
one cheap failure in 48 there is nothing to tune against: any change would either fit `rf-05`
alone or turn the routers into always-cheap. The policy configs are frozen unchanged, and the
golden set, references and judge prompt were not edited after seeing these results.

**Held-out run (2027-01-02, run `20270101-235824-7ffb9c`).** The 32 questions never used
for any decision, run once with the frozen configs. It cost **$0.453** against a $2 cap.

| Policy | Pass | Partial | Judge score | Cost per question | Cost vs always-strong | Latency p50 / p95 | Sent to strong |
|---|---|---|---|---|---|---|---|
| always-cheap (Haiku 5.5) | 29 / 32 | 3 | 95.3% | $0.00016 | 7% | 1.8 s / 10.2 s | 0% |
| always-strong (Sonnet 5.6) | 31 / 32 | 1 | 98.4% | $0.00235 | 100% | 2.4 s / 4.3 s | 100% |
| always-strong-low (Sonnet 5.6, low effort) | 31 / 32 | 1 | 98.4% | $0.00190 | 81% | 2.2 s / 3.4 s | 100% |
| heuristic | 30 / 32 | 2 | 96.9% | $0.00119 | 51% | 2.0 s / 10.2 s | 47% |
| classifier | 29 / 32 | 3 | 95.3% | $0.00079 | 33% | 1.9 s / 10.2 s | 22% |
| cascade | 30 / 32 | 2 | 96.9% | $0.00062 | 26% | 2.9 s / 11.3 s | 12.5% |

Latency ran on 4 workers on a heavily loaded machine, so treat it as relative, not absolute.
No answer was judged *fail*; every miss is a *partial*: a correct answer that left out a detail
the reference asks for.

- **The gap between tiers is 2 questions out of 32.** Haiku's partials are `rf-15`, `rs-03` and
  `rs-13`; Sonnet's only partial is `rs-03`, which every policy missed the same way.
- **The cascade recovered one of the two** (`rf-15`, where Haiku's self-check escalated), at 26%
  of the cost of always-strong. It also escalated `rf-16` and `rs-04`, which did not need it,
  and `rs-03`, where escalating did not help. It kept `rs-13` on the cheap tier.
- **The heuristic reached the same 30 / 32 at twice the cascade's cost** (51%), and the
  classifier only matched always-cheap (29 / 32) while paying 33%.
- **This is too small to rank the routers.** One question is 3 points here. Over all 80
  questions (dev plus held-out), always-cheap passed 76 and always-strong 78.

**Conclusion.** On this handbook, Haiku 5.5 alone answers almost everything, at about 5–7% of
the cost of always using Sonnet 5.6. The cascade is the best router measured here: it closes part
of the small gap at about a quarter of the cost. But the gap it closes is one or two questions
out of 32, so the honest reading is that routing buys little on this workload. What the project
does show is how to measure that before building a router: keep always-cheap in the comparison,
freeze the configs before the held-out run, and report the result even when the cheap baseline
wins. Latency is the one cost the cascade adds: its median is 2.9 s against 1.8 s for always-cheap,
because escalated questions pay for two answers and a check. Haiku's slow tail (p95 about 10 s,
against about 4 s for Sonnet) carries into every policy that uses it.

## Cost of one evaluation run

From `llm-router estimate --profile claude`, with prices checked on **2026-12-29** at
<https://platform.claude.com/docs/en/about-claude/pricing> (USD per million tokens):

| Model | Role | Input | Output | Cache read |
|---|---|---|---|---|
| claude-haiku-5-5 | cheap tier, self-check | 0.10 | 0.50 | 0.01 |
| claude-sonnet-5-6 | strong tier | 2 | 10 | 0.10 |
| claude-opus-5-6 | judge | 4 | 20 | 0.20 |

| Run | Questions | Expected cost | Proposed hard cap |
|---|---|---|---|
| Smoke test (2 per type) | 8 | ~$0.23 (measured: $0.115) | $1 |
| Dev | 48 | ~$1.34 (measured: $0.594) | $2.50 |
| Held-out | 32 | ~$0.90 (measured: $0.453) | $2 |

In the measured runs, about two thirds of the cost (66–68%) was the Opus judge. Haiku 5.5 is priced higher above 100K input tokens; these
prompts are about 2.5K tokens. The estimate assumes ~300 output tokens per answer, ~250 per
self-check and ~250 per judge call (thinking included, since it is billed as output): about
double what the smoke test measured. The real cost is computed from the token usage each
call returns, and the cap limits what a run can actually spend.

## Decisions worth knowing

- **No refusal fallbacks.** The Claude API can retry a refused request on another model
  automatically. That is turned off here, so the model under test is never silently swapped.
  A refused answer is recorded as `refused`, scores 0, and the cascade escalates it.
- **Effort is set explicitly** on every call. On these models thinking cannot be turned off,
  is billed as output, and defaults to medium effort.
- **The handbook is in every system prompt, cached.** Questions are open-book, so the test is
  about reasoning over the given text, not about what each model memorized.
- **Routing cost counts.** The cascade's self-check is part of its cost and latency. The
  judge's cost is reported separately, because it is the cost of evaluating, not of serving.
- **Latency is the sum of recorded call times** for each policy's calls, in order. It is not
  measured under load.

## What is not verified

- **Real models were run three times only** (smoke, dev, held-out, 2027-01-01/02), on one
  fictional handbook. Nothing here says how the tiers compare on other content.
- **The OpenAI-compatible client** (Gemini, OpenRouter) is written and tested with stubs
  only. No profile in `config/models.toml` uses it yet.
- **The judge has not been checked against human grades.** A 32-question held-out set also
  means a few points of difference between policies is noise: one question is 3.1 points.
- **The golden set and its difficulty labels are one author's judgement.** The questions and
  the handbook are fictional, so there is no real user data, and also no real traffic mix.
- **The committed classifier** was trained on the author's difficulty labels, not on where
  the cheap model actually fails. `llm-router train --target cheap_fails` can refit it on
  a dev run. That was not done: dev had a single cheap failure, too few to learn from.
- **The dashboard** has been opened and checked only on simulated runs.
- **Prices change.** They are dated in `src/llm_router/pricing.py` and can be overridden
  with `LLM_ROUTER_PRICES`.

## Credits

The judge, pricing, run store, gate and golden-set loader are adapted from
[rag-evaluation-dashboard](https://github.com/piterramon33/rag-evaluation-dashboard)
(MIT). See `NOTICE`.

## License

MIT
