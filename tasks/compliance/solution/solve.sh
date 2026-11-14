#!/bin/bash
# Oracle solution: writes the ground-truth verdict.
# Evidence cites the first line of the first label file; it is not necessarily
# relevant to the scenario, so the oracle only exercises the verdict and the
# evidence-format checks (not the reasoning).
set -euo pipefail

LABELS_DIR="${LABELS_DIR:-/app/pesticide-labels}"
OUTPUT_DIR="${OUTPUT_DIR:-/app/output}"
mkdir -p "$OUTPUT_DIR"

LABELS_DIR="$LABELS_DIR" python3 - "$OUTPUT_DIR/answer.json" <<'PY'
import json, os, subprocess, sys

labels_dir = os.environ["LABELS_DIR"]
files = sorted(
    f for f in os.listdir(labels_dir)
    if not f.startswith(".") and os.path.isfile(os.path.join(labels_dir, f))
) if os.path.isdir(labels_dir) else []

label_file, quote = "", ""
if files:
    label_file = files[0]
    path = os.path.join(labels_dir, label_file)
    try:
        if path.lower().endswith(".pdf"):
            text = subprocess.run(["pdftotext", "-layout", path, "-"],
                                  capture_output=True, text=True).stdout
        else:
            text = open(path, errors="ignore").read()
        quote = next((l.strip() for l in text.splitlines() if l.strip()), "")
    except Exception:
        pass

answer = {
    "verdict": "{{verdict}}",
    "evidence": [
        {
            "label_file": label_file,
            "quote": quote,
            "explanation": "Oracle answer: ground-truth verdict.",
        }
    ],
}
with open(sys.argv[1], "w") as f:
    json.dump(answer, f, indent=2)
PY
