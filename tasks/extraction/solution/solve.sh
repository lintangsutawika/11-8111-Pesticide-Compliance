#!/bin/bash
# Oracle: write the reference annotation (if one exists for this case). References made
# before the schema gained fields get those fields as not_mentioned / [].
set -euo pipefail
OUTPUT_DIR="${OUTPUT_DIR:-/app/output}"
SOLUTION_DIR="${SOLUTION_DIR:-$(cd "$(dirname "$0")" && pwd)}"
mkdir -p "$OUTPUT_DIR"
if [[ -f "$SOLUTION_DIR/reference.json" ]]; then
    python3 - "$SOLUTION_DIR/reference.json" "$OUTPUT_DIR/extraction.json" <<'PY'
import json, sys
ref = json.load(open(sys.argv[1]))
for f in ["product_name", "label_text_cited"]:
    ref.setdefault(f, []); ref.setdefault(f + "-passage", [])
for f in ["application_time", "applicator", "target", "nearby_sites", "buffer", "findings"]:
    ref.setdefault(f, "not_mentioned"); ref.setdefault(f + "-passage", "")
json.dump(ref, open(sys.argv[2], "w"), indent=2)
PY
else
    echo '{"case_id": "{{task_id}}"}' > "$OUTPUT_DIR/extraction.json"
fi
