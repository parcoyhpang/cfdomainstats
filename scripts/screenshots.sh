#!/bin/zsh
# Regenerate README screenshots from synthetic demo data (never uses your real stats or token).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
DEMO="$(mktemp -d)/cfdemo"; RAW="$(mktemp -d)/raw"
CFSTATS_HOME="$DEMO" .venv/bin/python -m cfstats demo >/dev/null
CFSTATS_DEMO=1 CFSTATS_HOME="$DEMO" CFSTATS_SCREENSHOTS="$RAW" .venv/bin/python -m cfstats app
.venv/bin/python scripts/compose_marketing.py "$RAW" docs/screenshots
