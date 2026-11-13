# 11-8111-Pesticide-Compliance

Harbor task generator: decide whether a scenario violates pesticide label requirements.

## Layout

```
pesticide-labels/     # put label documents here (PDF/TXT/MD); copied into every task
task-template/        # Harbor task template ({{scenario}}, {{verdict}}, ... placeholders)
  instruction.md      # agent prompt; scenario injected here
  task.toml
  environment/Dockerfile   # labels at /app/pesticide-labels, poppler-utils for pdftotext
  solution/solve.sh   # oracle: writes ground-truth verdict
  tests/test.sh       # verifier entrypoint -> /logs/verifier/reward.txt
  tests/verify.py     # checks verdict + evidence format
scripts/
  main.py             # JSONL -> tasks/<id>/
  run_agent.sh        # generate tasks + `harbor run` + summarize
  summarize.py        # metrics for a finished job
examples/scenarios.jsonl
```

## Usage

```bash
python scripts/main.py examples/scenarios.jsonl --output-dir tasks/
harbor run -p tasks/ -a oracle              # sanity check
```

Input JSONL: `{"scenario": "...", "verdict": "violation" | "no_violation"}` (optional `id`).

## Agent output

The agent writes `/app/output/answer.json`:

```json
{"verdict": "violation",
 "evidence": [{"label_file": "x.pdf", "quote": "verbatim label text", "explanation": "..."}]}
```

Reward is 1 when the verdict is correct and the evidence is well-formed (it must be non-empty, and each cited file must exist).
Whether each quote appears verbatim in its cited label is logged to `/logs/verifier/details.json`;
set `REQUIRE_GROUNDED_QUOTES = True` in `task-template/tests/verify.py` to make it count toward the reward.

## Running an agent

Requires Docker and Harbor (`uv tool install harbor`; the script falls back to `uvx harbor`).
Put API keys in `.env` (e.g. `ANTHROPIC_API_KEY=...`).

```bash
AGENT=oracle ./scripts/run_agent.sh examples/scenarios.jsonl          # sanity check: should score 1.0
./scripts/run_agent.sh examples/scenarios.jsonl                       # openhands + anthropic/claude-opus-5-5
AGENT=terminus-2 MODEL=openai/gpt-5 ./scripts/run_agent.sh            # reuse existing tasks/
./scripts/run_agent.sh -- -l 5 -i 'example-*'                         # extra flags go to `harbor run`
python scripts/summarize.py jobs/<job_name> --csv results.csv         # re-summarize a finished job
```

Env vars: `AGENT`, `MODEL`, `TASKS_DIR`, `JOBS_DIR`, `JOB_NAME`, `N_CONCURRENT`, `N_ATTEMPTS`, `ENV` (docker/modal/daytona/...), `ENV_FILE`.
The summary reports reward, verdict accuracy, confusion matrix, evidence well-formedness and quote grounding.
