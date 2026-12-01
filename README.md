# 11-8111-Pesticide-Compliance

A benchmark of pesticide-use scenarios built from OISC (Office of Indiana State Chemist)
enforcement records. A system reads a scenario, looks up the product labels, and decides
whether it violates the label, citing the label text as evidence.

The benchmark is built and evaluated with [Harbor](https://github.com/laude-institute/harbor)
tasks in three stages, each run by an agent (OpenHands by default):

```
data/cases/*.txt ──extraction──▶ extractions.jsonl ──scenario──▶ scenarios/<pair>.json ──compliance──▶ results
 (case records)     (1 task/case)  (facts + passages)  (1 task/case)  (scenario, verdict)  (1 task/scenario)
```

## Layout

```
instructions/
  EXTRACTION_GUIDELINES.md   annotation rules for the extraction stage (inlined into each task)
  SCENARIO_GUIDELINES.md     scenario-writing rules (inlined into each scenario task)
  SCENARIO_RUBRIC.md         rubric the scenario judge scores against (also shown to the writer)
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
  collect.py                 job outputs -> extractions.jsonl / scenarios.jsonl (+ scenarios/ pair files)
  summarize.py               metrics for any job
data/
  cases/<case_id>.txt        531 OISC case records (text, `pdftotext -layout` of the case PDFs)
  annotations.jsonl          reference annotations for 245 cases (DeepSeek + repairs), used to score extraction
  extractions_opus.jsonl     Claude Opus 5.5 extractions for the other 286 cases (not human-reviewed)
pesticide-labels/            label PDFs (named <EPA reg no>-<date>.pdf; gitignored, from EPA PPLS)
scenarios/<pair_id>.json     benchmark items, one file per pair (case item + twin) with a review status
results/                     compliance results per model (one JSONL per run)
dashboard/                   data overview page: index.html (built), template.html, build.py
datasets/                    built task instances (generated, gitignored)
jobs/                        Harbor results (generated, gitignored)
```

## Current data

| | Count |
|---|---|
| Case records | 531 (PS21 to PS26) |
| Extractions | 531: 245 reference annotations, 286 by Claude Opus 5.5 |
| Scenario pairs | 166: 129 approved, 37 rejected, 0 pending |
| Benchmark items | 258 (the two items of each approved pair) |

A case becomes a scenario target when its extraction has `application_violation: yes`, or a
`no_violation` verdict with application details (`scenario_target` in `build_tasks.py`). 259 of
the 531 cases are targets. The rest are licensing, registration, sales or record-keeping cases
that a label cannot settle. Targets without a pair were skipped by the writer (no clean twin,
or the label is missing or unreadable) or left out as duplicates.

125 of the pairs were written by Claude Opus 5.5 and 41 by GPT-5.5 (`job` in each pair file).
Every pair was reviewed by a human; only approved pairs go into the benchmark.

## Dashboard

`dashboard/index.html` is a single-page overview of the data: case counts, what the cases were
about, where each usable case stands, the review status of the pairs, the stage 3 results, and a
searchable table of all 531 cases. Open the file in a browser, or serve it:

```bash
python3 dashboard/build.py                                        # rebuild from the repo data
python3 -m http.server 8790 --bind 127.0.0.1 --directory dashboard   # http://127.0.0.1:8790
```

## Pipeline

```bash
# 1. Extraction: one task per case; scored against data/annotations.jsonl
python3 scripts/build_tasks.py extraction                 # --ids PS24-0270 ... / --limit N
./scripts/extract.sh                                      # -> jobs/<job>/extractions.jsonl

# 2. Scenario generation: seeded by extractions (reference annotations or step 1 output)
python3 scripts/build_tasks.py scenario --extractions jobs/<extraction-job>/extractions.jsonl
#    (for the 286 cases without a reference annotation: --extractions data/extractions_opus.jsonl)
./scripts/generate_scenarios.sh                           # -> jobs/<job>/scenarios.jsonl
python3 scripts/collect.py jobs/<job> --kind scenario --pairs-only --to-dir scenarios
# Human check: edit scenarios/<pair_id>.json and set "review": {"status": "approved", ...}
# (or "rejected"). Files that are no longer "pending" are never overwritten by collect.py.

# 3. Compliance benchmark: one task per item (two per pair), all labels available
python3 scripts/build_tasks.py compliance --status approved      # reads scenarios/

./scripts/eval.sh
```

Any stage can be sanity-checked without an LLM with `AGENT=oracle` (extraction's oracle is the
reference annotation; scenario's oracle is a crude template, so it is expected to fail checks).
Extra flags after `--` go to `harbor run`, e.g. `./scripts/eval.sh -- -i 'ps24-0270' -l 5`.

### What each verifier scores

| Stage | Reward | Also reported |
|---|---|---|
| extraction | mean per-field agreement with the reference annotation (exact for categorical fields, Jaccard for `epa_id`/`law`, token-F1 for application details); 0 if the schema is invalid | passage faithfulness (passages verbatim in the record), per-field disagreements |
| scenario | 0 unless all hard checks pass (valid JSON, target verdict, no outcome words, no case number, no names from the record, only the case's EPA numbers); then the mean LLM-judge rubric score (faithful, complete, neutral, derivable, evidence, anonymous; 0–2 each, /2). A scenario is *passed* (collected) only if no rubric criterion scores 0 | evidence quotes grounded in the labels, judge reasons and suggested fix in `verifier/details.json` |
| compliance | 1 if the verdict is right and the evidence is well-formed | evidence quotes grounded in the labels |

The scenario judge (`tasks/scenario/tests/judge.py`) runs in the verifier and calls an
OpenAI-compatible endpoint: `JUDGE_MODEL` (default `us.anthropic.claude-sonnet-5`, a
different family from the gpt-oss writer), `JUDGE_BASE_URL`/`JUDGE_API_KEY` (default to
`LLM_BASE_URL`/`LLM_API_KEY`). `JUDGE=off` skips it (reward = hard checks only). The
judge sees the record, extraction, labels, guidelines and rubric.

`scenario` tasks get only the labels for that case's EPA numbers; `compliance` tasks get all labels,
so the agent has to find the right one.

## Results

### Compliance: Claude Opus 5.5 (2026-12-01)

272 items, from the 136 pairs that were approved at the time of the run. Per-item results are in
`results/compliance_opus55.jsonl`.

| | Right | |
|---|---|---|
| All items | 252 / 272 | 92.6% |
| Expected `possible_violation` | 134 / 136 | 98.5% |
| Expected `proceed` | 118 / 136 | 86.8% |
| Pairs with both items right | 116 / 136 | 85.3% |
| Items from pairs written by Opus 5.5 | 202 / 216 | 93.5% |
| Items from pairs written by GPT-5.5 | 50 / 56 | 89.3% |

18 of the 20 misses are `proceed` items answered `possible_violation`. No pair had both items
wrong. In 248 of 272 answers every evidence quote was found in the cited label (the verifier
reports this but does not require it for the reward).

This run did not use Harbor. Claude Opus 5.5 agents in a Claude Code session
answered the tasks built by `build_tasks.py compliance --status approved`, and each answer was
scored with the task's own `tests/verify.py`:

- Each item got a neutral id and a folder holding only its `instruction.md`. The agents could
  read that file and the labels, not the answer key, the scenarios or the case records.
- The two items of a pair went to different agents. Each agent answered 11 or 12 items.
- The labels were converted to text ahead of time (`pdftotext`, with and without `-layout`).

#### Review of the 20 misses

Each miss was checked against the label text, and a human decided on the result:

- 13 were model mistakes. The model assumed a fact the question does not state (an inversion, a
  growth stage) or relied on an advisory line. These pairs stay approved.
- 7 pairs were rejected: PS22-0228 (the `proceed` twin breaks a binding label rule) and
  PS23-0338, PS24-0142, PS24-0294, PS24-0296, PS25-0084 and PS26-0291 (the `proceed` item is
  arguable). The reason is in each pair's review notes.

On the 129 pairs that remain (258 items), the same answers score 245 / 258 (95.0%):
127 / 129 on `possible_violation` items and 118 / 129 on `proceed` items. This second number is
after the fact. The 7 pairs were removed because the model disagreed with them, so it favors
this model and should not be compared with a fresh run of another model on the 258 items.

#### Limits of this run

- Opus 5.5 also wrote 108 of the 136 pairs in the run, so it is mostly answering its own questions.
- The rubric judge was never run on the scenarios.
- One agent's final self-check listed other items' answer files after it had written its own
  answers.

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
`CONTEXT_WINDOW` / `MAX_OUTPUT_TOKENS` (token caps for models OpenHands doesn't know),
`JUDGE`, `JUDGE_MODEL`, `JUDGE_BASE_URL`, `JUDGE_API_KEY` (scenario judge).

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
