#!/usr/bin/env bash
# Run an agent on one stage's built tasks with Harbor, then summarize (and collect outputs).
# Usually called through scripts/eval.sh, scripts/extract.sh or scripts/generate_scenarios.sh.
#
# Usage:
#   ./scripts/run_harbor.sh <compliance|extraction|scenario> [-- extra harbor run args...]
#
# Credentials come from .env:
#   LLM_API_KEY, LLM_BASE_URL, LLM_MODEL   LiteLLM proxy (e.g. litellm_proxy/azure_ai/gpt-oss-120b)
#   SAIL_KEY                               only for ENV=sail (exported as SAIL_API_KEY)
#
# Optional env overrides (defaults shown):
#   ENV=docker              sandbox: docker (Docker/Colima), podman (abci), sail, modal, ...
#   AGENT=openhands  MODEL=$LLM_MODEL  OPENHANDS_VERSION=1.6.0
#   CONTEXT_WINDOW=131072  MAX_OUTPUT_TOKENS=16384
#   TASKS_DIR=datasets/<kind>  JOBS_DIR=jobs  JOB_NAME=<kind>-<agent>-<model>-<time>
#   N_CONCURRENT=4  N_ATTEMPTS=1  ENV_FILE=.env
#   TRIM_EVERY=300          seconds between task-image cleanup + Colima disk trims (ENV=docker with Colima)
set -euo pipefail
cd "$(dirname "$0")/.."

KIND="${1:-}"
case "$KIND" in
    compliance|extraction|scenario) shift ;;
    *) echo "usage: $0 <compliance|extraction|scenario> [-- harbor args]" >&2; exit 2 ;;
esac
[[ "${1:-}" == "--" ]] && shift
EXTRA_ARGS=("$@")

ENV_FILE="${ENV_FILE:-.env}"
if [[ -f "$ENV_FILE" ]]; then
    set -a; source "$ENV_FILE"; set +a
fi

AGENT="${AGENT:-openhands}"
MODEL="${MODEL:-${LLM_MODEL:-}}"
TASKS_DIR="${TASKS_DIR:-datasets/$KIND}"
JOBS_DIR="${JOBS_DIR:-jobs}"
N_CONCURRENT="${N_CONCURRENT:-4}"
N_ATTEMPTS="${N_ATTEMPTS:-1}"
ENV="${ENV:-docker}"
# The Sail SDK reads SAIL_API_KEY; .env provides SAIL_KEY.
if [[ -z "${SAIL_API_KEY:-}" && -n "${SAIL_KEY:-}" ]]; then export SAIL_API_KEY="$SAIL_KEY"; fi
# Pin sail<0.18: sail 0.18 removed Sailbox.size_for, which harbor 0.25's Sail
# environment still calls. The extra is harmless for other environments.
HARBOR="${HARBOR:-uvx --from harbor[sail]==0.25.0 --with sail==0.17.2 harbor}"

[[ -d "$TASKS_DIR" ]] || {
    echo "no tasks in $TASKS_DIR/ — build them first: python3 scripts/build_tasks.py $KIND" >&2
    exit 1
}

safe_model="${MODEL//\//_}"
JOB_NAME="${JOB_NAME:-${KIND}-${AGENT}-${safe_model:-none}-$(date +%Y%m%d-%H%M%S)}"

cmd=($HARBOR run
    -p "$TASKS_DIR"
    -a "$AGENT"
    -e "$ENV"
    -n "$N_CONCURRENT"
    -k "$N_ATTEMPTS"
    -o "$JOBS_DIR"
    --job-name "$JOB_NAME"
    --artifact /app/output
    # Auto-confirm passing host env vars into [verifier.env] (the scenario judge's
    # endpoint and key) instead of prompting.
    -y)

if [[ "$AGENT" != "oracle" ]]; then
    [[ -n "$MODEL" ]] || { echo "set LLM_MODEL in $ENV_FILE or MODEL=..." >&2; exit 2; }
    cmd+=(-m "$MODEL")
    # Pass the model name through untouched (Harbor would otherwise strip
    # the litellm_proxy/ prefix and route to the underlying provider).
    cmd+=(--skip-model-parsing-and-provider-mapping)
    [[ -n "${LLM_BASE_URL:-}" ]] && cmd+=(--base-url "$LLM_BASE_URL")
    [[ -n "${LLM_API_KEY:-}" ]] && cmd+=(--api-key-name LLM_API_KEY)
    if [[ "$AGENT" == "openhands" ]]; then
        # openhands-ai >=1.7 dropped openhands.core.main, which harbor's
        # openhands agent runs; 1.6.0 is the last release that has it.
        cmd+=(--ak "version=${OPENHANDS_VERSION:-1.6.0}")
        # OpenHands doesn't know litellm_proxy/* models and requests
        # max_output = full context window, which the proxy rejects.
        ctx="${CONTEXT_WINDOW:-131072}"
        max_out="${MAX_OUTPUT_TOKENS:-16384}"
        cmd+=(--ak "model_info={\"max_input_tokens\": $((ctx - max_out)), \"max_output_tokens\": $max_out}")
    fi
fi
cmd+=(${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"})

# Colima's VM disk is a sparse file on the Mac that grows with every trial (each one
# installs the agent into a fresh container) and does not shrink when Docker deletes
# things. Without trimming, a long job fills the Mac's disk and corrupts Docker's store.
# Harbor also keeps each finished trial's image (<task>__<id>__env-main, ~0.3 GB for
# scenario tasks), so images not used by a running container are removed first.
prune_task_images() {
    local inuse img
    inuse=$(docker ps --format '{{.Image}}' | sed 's/:latest$//')
    docker images --format '{{.Repository}}' | grep -E '__env-main$' | while read -r img; do
        grep -qxF "$img" <<<"$inuse" || docker rmi -f "$img:latest" >/dev/null 2>&1 || true
    done
}
trim_pid=""
if [[ "$ENV" == "docker" ]] && command -v colima >/dev/null && colima status >/dev/null 2>&1; then
    ( while sleep "${TRIM_EVERY:-300}"; do
          prune_task_images
          colima ssh -- sudo fstrim /var/lib/docker >/dev/null 2>&1 || true
      done ) &
    trim_pid=$!
fi

echo ">> [$KIND] ${cmd[*]}"
set +e
"${cmd[@]}"
status=$?
set -e
if [[ -n "$trim_pid" ]]; then
    kill "$trim_pid" 2>/dev/null || true
    prune_task_images
    colima ssh -- sudo fstrim /var/lib/docker >/dev/null 2>&1 || true
fi

JOB="$JOBS_DIR/$JOB_NAME"
echo
if [[ -d "$JOB" ]]; then
    python3 scripts/summarize.py "$JOB" --csv "$JOB/results.csv" || true
    if [[ "$KIND" != "compliance" ]]; then
        python3 scripts/collect.py "$JOB" --kind "$KIND" || true
    fi
fi
exit $status
