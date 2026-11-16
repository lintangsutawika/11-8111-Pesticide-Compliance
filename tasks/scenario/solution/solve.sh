#!/bin/bash
# Oracle: a template scenario assembled from the extraction seed. Only meant to
# exercise the pipeline; it is not a good scenario.
set -euo pipefail
OUTPUT_DIR="${OUTPUT_DIR:-/app/output}"
CASE_DIR="${CASE_DIR:-/app/case}"
mkdir -p "$OUTPUT_DIR"
python3 - "$CASE_DIR/extraction.json" "$OUTPUT_DIR/scenario.json" <<'PY'
import json, sys
e = json.load(open(sys.argv[1]))
def v(k):
    x = e.get(k, "not_mentioned")
    return None if x in ("not_mentioned", "unclear", "", None) else x
prods = ", ".join(f"EPA Reg. No. {x}" for x in e.get("epa_id") or [])
parts = [f"I am planning a pesticide application"
         f"{(' to ' + v('application_site')) if v('application_site') else ''}"
         f" using {prods or 'a pesticide product'}."]
for k, label in [("application_method", "Method"), ("application_rate", "Rate"),
                 ("equipment", "Equipment"), ("weather", "Weather")]:
    if v(k):
        parts.append(f"{label}: {v(k)}.")
parts.append("Can I go ahead with this?")
item = {"variant": "case", "scenario": " ".join(parts), "verdict": "{{target_verdict}}",
        "constructed": [], "evidence": []}
json.dump({"items": [item, {"variant": "twin", "skip_reason": "oracle template"}]},
          open(sys.argv[2], "w"), indent=2)
PY
