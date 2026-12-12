# Final compliance evaluation (140 tasks)

Scripts for the final eval set and the runs reported in Dec 2026. Shared code lives one level up
(`scripts/hpc_env.py`, `scripts/compliance.def`, `scripts/sampling_proxy.py`,
`scripts/rag_baseline.py`, `scripts/drtulu2_eval.py`).

## 1. Build the task set

```bash
git worktree add --detach ../cfsrc origin/counterfactuals      # source data (PR #9)
python3 scripts/final_eval/build_final_set.py --src ../cfsrc   # -> build/final/, datasets/compliance-final/
```

- 50 `case-` (25 violation / 25 proceed), 50 `struct-` (same cases as structured fields),
  20 `cfx-` (one extraction-edit counterfactual per case, 11/9), 20 `cfxstruct-`.
- `clean_struct.py` strips label rules and investigator / sampling findings from structured
  fields (explicit, reviewable substitutions).
- Also writes `final-meta.json` (kind, case, verdict, edited field, flip) and `final-gold.json`
  (310 gold label quotes; used only by RAG oracle conditions and the grounding report).
- The selection is hard-coded as ids; the rebuild is byte-identical to the evaluated set.

## 2. Agents (ABCI, hpc-sandbox Singularity, no SAIL)

`eval_final.pbs` runs Harbor 0.25 with OpenHands 1.6 or pi on the GPU reservation, one
Singularity sandbox per trial (`scripts/hpc_env.py`, image from `scripts/compliance.def`).
Each model's recommended sampling is injected per request by `scripts/sampling_proxy.py`:

| Model | Sampling |
|---|---|
| Qwen3.5-4B / 9B | temperature 1.0, top_p 0.95, top_k 20, min_p 0, presence_penalty 1.5, repetition_penalty 1.0, 32k output |
| DeepSeek-V4.1-Flash | temperature 1.0, top_p 1.0 |

32 concurrent trials per arm (DeepSeek 16), 30-min agent timeout, 2 attempts per job; jobs
`-q`/`-s` (attempts 1–2) and `-r` (3–4) give 4 runs. Timeouts count as failures (no reruns).

## 3. DR-Tulu2 (own harness)

`drtulu2_build.pbs` builds their services image; `drtulu2_run.pbs` serves the label corpus
through their BM25 service and runs `drtulu2.eval.generate`; `scripts/drtulu2_eval.py
prep|score` makes the corpus/questions and scores the final answers with the task verifier.

## 4. RAG baselines (LlamaIndex)

`scripts/rag_baseline.py --retriever none|bm25|oracle-chunk|oracle --gold build/final/final-gold.json`
(BM25 k=8 over 512-token chunks; `oracle` = gold quotes only; `oracle-chunk` = gold chunks padded
with BM25 to k=8, shuffled). Run through `sampling_proxy.py` with the same sampling as above.

## 5. Scoring and analysis

- Strict JSON: invalid / missing answers are a prediction of neither class.
- `final_status.py <job>`: per-job macro-F1, F1 per class, reward, no-answer %, errors.
- `runs_stats.py` (agents + DR-Tulu2, ABCI project dir) and `rag_stats.py` (local RAG jobs):
  mean ± std over 4 runs, overall and per task kind.
- `make_charts_final.py <dir with agent_stats.json and rag_stats.json>`: the three PNG charts.
- `cf_why.py` (why counterfactuals score higher), `oh_why.py` / `oh_tools.py` (OpenHands vs pi
  durations, tokens and tool use).
