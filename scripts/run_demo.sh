#!/usr/bin/env bash
# One-command demo: installs dependencies into .venv and walks through the graph.
# Works offline (no API key) except for the final `ask` step.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
. .venv/bin/activate
pip install -q -r requirements.txt
mkdir -p out

step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

step "What is in the Relate store (data/tradegraph/)"
python -m tradegraph stats

step "Assess all five (synthetic) customer inquiries"
python -m tradegraph inquiries

step "Explain INQ-003: hidden ownership + transshipment hub"
python -m tradegraph risk INQ-003 --html out/INQ-003.html

step "Explain INQ-005: two-hop control path through a Cyprus holding"
python -m tradegraph risk INQ-005 --html out/INQ-005.html

step "Screen a name: full-text + vector index, then walk the network"
python -m tradegraph screen "Sovcomflot"

step "Transshipment signal: Armenia -> Russia/Belarus, integrated circuits"
python -m tradegraph diversion AM 8542

step "Showcase query: dual-use diversion hubs"
python -m tradegraph query queries/03_diversion_hubs.cypher --width 40

if [ -n "${SILICONFLOW_API_KEY:-}" ] || grep -qs '^SILICONFLOW_API_KEY=.\+' .env; then
  step "GraphRAG: ask a question in plain language"
  python -m tradegraph ask "Should we ship integrated circuits to Steppe Components in Kazakhstan (INQ-003)? Why?"
else
  step "Skipping 'ask' (no SILICONFLOW_API_KEY); showing the retrieved graph facts instead"
  python -m tradegraph ask "Who controls Sovcomflot (Cyprus) Ltd?"
fi

step "Done. Open out/INQ-003.html and out/INQ-005.html in a browser to explore the evidence graphs."
