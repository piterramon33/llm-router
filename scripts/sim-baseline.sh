#!/usr/bin/env bash
# Offline: rebuild the simulated dev run, write data/baseline.json, then gate a fresh run.
set -euo pipefail
cd "$(dirname "$0")/.."
L=.venv/Scripts/llm-router.exe
rm -f .llm-router/ledger.db .llm-router/runs.db
$L run --profile fake --split dev --label sim-dev --quiet
$L report --label sim-dev --output .llm-router/sim-dev-report.md
$L baseline --label sim-dev
tmp=$(mktemp -d)
$L run --profile fake --split dev --label ci --quiet --db "$tmp/runs.db" --ledger "$tmp/ledger.db"
$L gate --label ci --db "$tmp/runs.db"
