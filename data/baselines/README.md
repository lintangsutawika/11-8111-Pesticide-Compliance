# Baseline: gemma3 scenarios

`gemma3_scenarios.jsonl` holds 112 scenarios from an earlier automated pipeline I built, one per case. Each scenario was written by a local gemma3 model: 47 by `gemma3:4b` (first draft) and 65 by `gemma3:12b` (redraft). They are third-person descriptions of what happened, with a verdict of `Comply` (48) or `Not comply` (64).

Each line has `case_id`, `draft`, `model`, `scenario` and `verdict`.

## How it compares with scenarios/

`scripts/compare_baseline.py` runs both sets through the same hard checks the scenario verifier uses (`tasks/scenario/tests/verify.py`), with the spec `build_tasks.py` builds for each case. It does not call an LLM, so there are no rubric scores or evidence checks yet.

40 cases are in both sets. For the benchmark, only the case item of each pair is scored.

| Check | Baseline, all 112 | Baseline, 40 shared | Benchmark, 40 shared |
|---|---|---|---|
| at least 40 words | 89% | 100% | 100% |
| no outcome terms | 98% | 98% | 100% |
| no exact date | 14% | 5% | 100% |
| no road numbers | 87% | 85% | 100% |
| no case number | 100% | 100% | 100% |
| no names from the record | 91% | 90% | 100% |
| no town names | 21% | 22% | 100% |
| only the case's EPA numbers | 100% | 100% | 100% |
| passes every check | 2% | 0% | 100% |

Almost all baseline failures come from exact dates and town names. My pipeline was not written to these rules, so this mostly shows the format gap. The benchmark items were written to pass them.

Other differences:

- The baseline is third person and describes the application after it happened. The benchmark is a first-person question about a planned application.
- Median length is 60 words for the baseline and 114.5 words for the benchmark (all 82 items).
- The baseline verdict matches the verdict the record supports (`build_tasks.scenario_target` on `data/annotations.jsonl`) for all 112 cases.

## Cases the benchmark does not cover yet

72 baseline cases have no pair file in `scenarios/`: 39 no-violation cases and 33 violation cases. The 39 no-violation cases are real negatives. They could seed more `proceed` items next to the twins.

## Verifier note

`ROAD_NUMBER` matches zip codes such as `IN 46936`, because `IN` followed by digits looks like a state road. The scenario still leaks a location, so the item fails either way, but under the wrong check.

## Not done yet

- Rubric judge scores for the baseline. This needs `JUDGE_API_KEY` or `LLM_API_KEY`.
- Evidence checks. These need the label PDFs in `pesticide-labels/`.
- Running the compliance benchmark on both sets, to see which one is harder for a model.

## Rerun

```bash
python3 scripts/compare_baseline.py data/baselines/gemma3_scenarios.jsonl --out report.json
```
