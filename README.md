# 11-8111-Pesticide-Compliance

Harbor task generator: decide whether a scenario violates pesticide label requirements.

## Layout

```
pesticide-labels/     # put label documents here (PDF/TXT/MD); copied into every task
template/             # Harbor task template ({{scenario}}, {{verdict}}, ... placeholders)
  instruction.md      # agent prompt; scenario injected here
  task.toml
  environment/Dockerfile   # labels at /app/pesticide-labels, poppler-utils for pdftotext
  solution/solve.sh   # oracle: writes ground-truth verdict
  tests/test.sh       # verifier entrypoint -> /logs/verifier/reward.txt
  tests/verify.py     # checks verdict + evidence format
main.py               # JSONL -> tasks/<id>/
examples/scenarios.jsonl
```

## Usage

```bash
python main.py examples/scenarios.jsonl --output-dir tasks/
harbor run -p tasks/ -a oracle      # sanity check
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
set `REQUIRE_GROUNDED_QUOTES = True` in `template/tests/verify.py` to make it count toward the reward.
