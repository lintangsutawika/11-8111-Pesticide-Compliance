#!/usr/bin/env bash
# Run an LLM agent on the pesticide-compliance tasks with Harbor, then summarize.
#
# Usage:
#   ./scripts/run_agent.sh [scenarios.jsonl] [-- extra harbor run args...]
#
# Config via env vars (defaults shown):
#   AGENT=openhands                   harbor agent (openhands, claude-code, terminus-2, codex, oracle, ...)
#   MODEL=anthropic/claude-opus-5-5   model passed to the agent (ignored for oracle)
#   TASKS_DIR=tasks                   where generated tasks live
#   JOBS_DIR=jobs                     where harbor writes results
#   JOB_NAME=<agent>-<model>-<time>
#   N_CONCURRENT=4  N_ATTEMPTS=1  ENV=docker
#   ENV_FILE=.env                     loaded if present (e.g. ANTHROPIC_API_KEY=...)
#
# Examples:
#   ./scripts/run_agent.sh examples/scenarios.jsonl                  # regenerate tasks + run openhands
#   AGENT=oracle ./scripts/run_agent.sh examples/scenarios.jsonl     # sanity-check the tasks
#   AGENT=terminus-2 MODEL=openai/gpt-5 ./scripts/run_agent.sh       # reuse existing tasks/
#   ./scripts/run_agent.sh -- -l 5 -i 'example-*'                    # pass extra flags to harbor
set -euo pipefail
cd "$(dirname "$0")/.."

AGENT="${AGENT:-openhands}"
MODEL="${MODEL:-anthropic/claude-opus-5-5}"
TASKS_DIR="${TASKS_DIR:-tasks}"
JOBS_DIR="${JOBS_DIR:-jobs}"
N_CONCURRENT="${N_CONCURRENT:-4}"
N_ATTEMPTS="${N_ATTEMPTS:-1}"
ENV="${ENV:-docker}"
ENV_FILE="${ENV_FILE:-.env}"
HARBOR="${HARBOR:-$(command -v harbor >/dev/null && echo harbor || echo 'uvx harbor')}"

JSONL=""
if [[ $# -gt 0 && "$1" != "--" ]]; then JSONL="$1"; shift; fi
[[ "${1:-}" == "--" ]] && shift
EXTRA_ARGS=("$@")

if [[ -n "$JSONL" ]]; then
    echo ">> generating tasks from $JSONL -> $TASKS_DIR"
    rm -rf "$TASKS_DIR"
    python3 scripts/main.py "$JSONL" --output-dir "$TASKS_DIR"
fi
[[ -d "$TASKS_DIR" ]] || { echo "no tasks in $TASKS_DIR; pass a scenarios.jsonl" >&2; exit 1; }

safe_model="${MODEL//\//_}"
JOB_NAME="${JOB_NAME:-${AGENT}-${safe_model}-$(date +%Y%m%d-%H%M%S)}"

cmd=($HARBOR run
    -p "$TASKS_DIR"
    -a "$AGENT"
    -e "$ENV"
    -n "$N_CONCURRENT"
    -k "$N_ATTEMPTS"
    -o "$JOBS_DIR"
    --job-name "$JOB_NAME"
    --artifact /app/output/answer.json)
[[ "$AGENT" != "oracle" ]] && cmd+=(-m "$MODEL")
[[ -f "$ENV_FILE" ]] && cmd+=(--env-file "$ENV_FILE")
cmd+=(${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"})

echo ">> ${cmd[*]}"
set +e
"${cmd[@]}"
status=$?
set -e

echo
python3 scripts/summarize.py "$JOBS_DIR/$JOB_NAME"
exit $status
