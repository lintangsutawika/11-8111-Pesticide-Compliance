#!/bin/bash
# Oracle: write the reference annotation (if one exists for this case).
set -euo pipefail
OUTPUT_DIR="${OUTPUT_DIR:-/app/output}"
SOLUTION_DIR="${SOLUTION_DIR:-$(cd "$(dirname "$0")" && pwd)}"
mkdir -p "$OUTPUT_DIR"
if [[ -f "$SOLUTION_DIR/reference.json" ]]; then
    cp "$SOLUTION_DIR/reference.json" "$OUTPUT_DIR/extraction.json"
else
    echo '{"case_id": "{{task_id}}"}' > "$OUTPUT_DIR/extraction.json"
fi
