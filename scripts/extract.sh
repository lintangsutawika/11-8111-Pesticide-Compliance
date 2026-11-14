#!/usr/bin/env bash
# Run the extraction stage: one OpenHands trial per case record; outputs -> jobs/<job>/extractions.jsonl.
# Tasks must be built first: python3 scripts/build_tasks.py extraction
# Usage: ./scripts/extract.sh [-- extra harbor run args]   (env vars: see scripts/run_harbor.sh)
exec "$(dirname "$0")/run_harbor.sh" extraction "$@"
