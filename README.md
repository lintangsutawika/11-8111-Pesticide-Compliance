# 11-8111-Pesticide-Compliance

A benchmark of pesticide-use scenarios built from OISC (Office of Indiana State Chemist)
enforcement records. A system reads a scenario, looks up the product labels, and decides
whether it violates the label, citing the label text as evidence.

The benchmark is built and evaluated with [Harbor](https://github.com/laude-institute/harbor)
tasks in three stages, each run by an agent (OpenHands by default):

```
data/cases/*.txt ──extraction──▶ extractions.jsonl ──scenario──▶ scenarios.jsonl ──compliance──▶ results
 (case records)     (1 task/case)  (facts + passages)  (1 task/case)  (scenario, verdict)  (1 task/scenario)
```

## Layout

```
instructions/
  EXTRACTION_GUIDELINES.md   annotation rules for the extraction stage (inlined into each task)
  SCENARIO_GUIDELINES.md     scenario-writing rules (TODO; inlined into each scenario task)
tasks/                       Harbor task templates ({{placeholders}} filled by build_tasks.py)
  extraction/                case record -> one JSON object per EXTRACTION_GUIDELINES.md
  scenario/                  record + extraction + that case's labels -> neutral scenario + evidence
  compliance/                scenario + all labels -> violation / no_violation + evidence
scripts/
  build_tasks.py             build tasks/<kind> instances into datasets/<kind>/<id>/
  extract.sh                 run the extraction stage           (-> run_harbor.sh extraction)
  generate_scenarios.sh      run the scenario stage             (-> run_harbor.sh scenario)
  eval.sh                    run the compliance benchmark       (-> run_harbor.sh compliance)
  run_harbor.sh              shared runner: .env, agent/model flags, summarize, collect
  collect.py                 job outputs -> extractions.jsonl / scenarios.jsonl
  summarize.py               metrics for any job
data/
  cases/<case_id>.txt        245 OISC case records (text)
  annotations.jsonl          reference annotations (DeepSeek + repairs) used to score extraction
pesticide-labels/            label PDFs (named <EPA reg no>-<date>.pdf)
scenarios/scenarios.jsonl    hand-written / curated scenarios
datasets/                    built task instances (generated, gitignored)
jobs/                        Harbor results (generated, gitignored)
```

## Pipeline

```bash
# 1. Extraction: one task per case; scored against data/annotations.jsonl
python3 scripts/build_tasks.py extraction                 # --ids PS24-0270 ... / --limit N
./scripts/extract.sh                                      # -> jobs/<job>/extractions.jsonl

# 2. Scenario generation: seeded by extractions (reference annotations or step 1 output)
python3 scripts/build_tasks.py scenario --extractions jobs/<extraction-job>/extractions.jsonl
./scripts/generate_scenarios.sh                           # -> jobs/<job>/scenarios.jsonl

# 3. Compliance benchmark: one task per scenario, all labels available
python3 scripts/build_tasks.py compliance --scenarios jobs/<scenario-job>/scenarios.jsonl
./scripts/eval.sh
```

Any stage can be sanity-checked without an LLM with `AGENT=oracle` (extraction's oracle is the
reference annotation; scenario's oracle is a crude template, so it is expected to fail checks).
Extra flags after `--` go to `harbor run`, e.g. `./scripts/eval.sh -- -i 'ps24-0270' -l 5`.

### What each verifier scores

| Stage | Reward | Also reported |
|---|---|---|
| extraction | mean per-field agreement with the reference annotation (exact for categorical fields, Jaccard for `epa_id`/`law`, token-F1 for application details); 0 if the schema is invalid | passage faithfulness (passages verbatim in the record), per-field disagreements |
| scenario | 1 if all checks pass: valid JSON, target verdict, no outcome words (cited, violation, complaint, ...), no case number, no names from the record, only the case's EPA numbers | evidence quotes grounded in the labels |
| compliance | 1 if the verdict is right and the evidence is well-formed | evidence quotes grounded in the labels |

`scenario` tasks get only the labels for that case's EPA numbers; `compliance` tasks get all labels,
so the agent has to find the right one.

## Running

Credentials go in `.env`:

```bash
export LLM_API_KEY=...
export LLM_BASE_URL=https://...
export LLM_MODEL=litellm_proxy/<model>
export SAIL_KEY=...          # only for ENV=sail
```

Overrides (env vars): `ENV` (sandbox, default `docker`), `AGENT` (default `openhands`), `MODEL`,
`N_CONCURRENT`, `N_ATTEMPTS`, `TASKS_DIR`, `JOBS_DIR`, `JOB_NAME`, `OPENHANDS_VERSION` (1.6.0),
`CONTEXT_WINDOW` / `MAX_OUTPUT_TOKENS` (token caps for models OpenHands doesn't know).

### Sandboxes

| `ENV` | Where | Notes |
|---|---|---|
| `docker` (default) | Mac with Docker Desktop / OrbStack / Colima | free; images are cached, so the 296 MB label layer is built once |
| `podman` | abci | needs `uv tool install podman-compose`; run on a compute node with podman storage on node-local disk |
| `sail` | Sail cloud VMs | billed per VM; uploads the build context every trial; some networks block it |

Harbor pins (in `run_harbor.sh`): `harbor==0.25.0`, `sail==0.17.2` (0.18 breaks harbor 0.25),
`openhands-ai==1.6.0` (1.7+ dropped the module harbor launches).

### Known issue

gpt-oss-120b sometimes ends a turn with reasoning but no tool call; three in a row ends the
OpenHands run with no output. Try `-- --ak disable_tool_calls=true` or `N_ATTEMPTS=3`.
