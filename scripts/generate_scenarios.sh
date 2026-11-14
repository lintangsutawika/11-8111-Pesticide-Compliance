#!/usr/bin/env bash
# Run the scenario-generation stage; outputs -> jobs/<job>/scenarios.jsonl.
# Tasks must be built first: python3 scripts/build_tasks.py scenario
# Usage: ./scripts/generate_scenarios.sh [-- extra harbor run args]   (env vars: see scripts/run_harbor.sh)
exec "$(dirname "$0")/run_harbor.sh" scenario "$@"
