"""Streamlit comparison view: llm-router dashboard (needs the 'dashboard' extra)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from llm_router.report import METRIC_INFO, REFERENCE_CHEAP, REFERENCE_STRONG, format_value, pareto
from llm_router.store import DEFAULT_DB_PATH, Store


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH))
    return parser.parse_args(sys.argv[1:])


def _kind(policy: str) -> str:
    if policy in (REFERENCE_CHEAP, REFERENCE_STRONG):
        return "reference"
    if policy.startswith("always-"):
        return "reference (extra)"
    return "router"


def main() -> None:
    st.set_page_config(page_title="llm-router", layout="wide")
    store = Store(Path(_args().db))
    runs = [r for r in store.list_runs() if r["summary"]]
    if not runs:
        st.info("No runs yet. Try: llm-router run --profile fake --split dev")
        return
    labels = {
        f"{r['run_id']}  {r['label'] or ''}  [{r['profile']}, {r['split']}, {r['status']}]": r
        for r in runs
    }
    run = labels[st.sidebar.selectbox("Run", list(labels))]
    summary = run["summary"]
    st.title("Routing policies: quality against cost")
    if run["simulated"]:
        st.warning("Simulated run with the offline fake client: these numbers show how the tool "
                   "works, not how real models perform.")
    st.caption(f"{run['n_items']} questions from the {run['split']} split · profile "
               f"{run['profile']} · prices checked {run['config'].get('prices_checked_on')} · "
               f"git {run['git_sha']}")

    rows = []
    for policy in summary["policies"]:
        values = summary["overall"][policy]
        rows.append({"policy": policy, "kind": _kind(policy), **values})
    frame = pd.DataFrame(rows)

    chart = (
        alt.Chart(frame)
        .mark_point(size=160, filled=True)
        .encode(
            x=alt.X("cost_per_question_usd:Q", title="Cost per question (USD)",
                    scale=alt.Scale(zero=True)),
            y=alt.Y("quality:Q", title="Quality (judge score)", axis=alt.Axis(format="%"),
                    scale=alt.Scale(zero=False)),
            color=alt.Color("kind:N", title=None),
            shape=alt.Shape("kind:N", title=None),
            tooltip=["policy", alt.Tooltip("quality:Q", format=".1%"),
                     alt.Tooltip("cost_per_question_usd:Q", format="$.5f"),
                     alt.Tooltip("share_strong:Q", format=".0%", title="sent to strong")],
        )
    )
    text = alt.Chart(frame).mark_text(align="left", dx=9, dy=-6).encode(
        x="cost_per_question_usd:Q", y="quality:Q", text="policy:N"
    )
    st.altair_chart((chart + text).properties(height=420), use_container_width=True)
    st.caption("Up and to the left is better. Not beaten on both quality and cost: "
               + ", ".join(pareto(summary)))

    columns = ["quality", "pass_rate", "cost_per_question_usd", "cost_vs_strong",
               "quality_vs_strong", "latency_p50_ms", "latency_p95_ms", "share_strong",
               "judge_failures"]
    table = pd.DataFrame(
        {METRIC_INFO[c][0]: [format_value(METRIC_INFO[c][1], summary["overall"][p].get(c))
                             for p in summary["policies"]] for c in columns},
        index=summary["policies"],
    )
    st.subheader("All metrics")
    st.dataframe(table, use_container_width=True)

    st.subheader("Quality by slice")
    slice_rows = []
    for key, cells in sorted(summary["slices"].items()):
        for policy, values in cells.items():
            slice_rows.append({"slice": key, "policy": policy, "quality": values["quality"],
                               "n": values["n"]})
    slice_frame = pd.DataFrame(slice_rows)
    st.altair_chart(
        alt.Chart(slice_frame).mark_bar().encode(
            x=alt.X("quality:Q", axis=alt.Axis(format="%")),
            y=alt.Y("policy:N", title=None),
            color="policy:N",
            row=alt.Row("slice:N", title=None),
            tooltip=["slice", "policy", alt.Tooltip("quality:Q", format=".1%"), "n"],
        ).properties(height=110),
        use_container_width=True,
    )

    st.subheader("Per question")
    results = pd.DataFrame(store.results(run["run_id"]))
    policy = st.selectbox("Policy", summary["policies"])
    view = results[results["policy"] == policy][
        ["item_id", "qtype", "difficulty", "route", "verdict", "score", "cost_usd",
         "latency_ms", "answer"]
    ]
    st.dataframe(view, use_container_width=True, hide_index=True)


main()
