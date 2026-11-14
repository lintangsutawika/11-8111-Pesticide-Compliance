#!/usr/bin/env bash
# Evaluate an agent on the compliance benchmark (scenario -> violation / no_violation).
# Tasks must be built first: python3 scripts/build_tasks.py compliance
# Usage: ./scripts/eval.sh [-- extra harbor run args]   (env vars: see scripts/run_harbor.sh)
exec "$(dirname "$0")/run_harbor.sh" compliance "$@"
