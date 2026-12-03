"""Verifier for a pesticide-compliance task.

Pass/fail (exit code 0 = reward 1):
  1. answer.json exists and is valid JSON.
  2. `verdict` equals the expected verdict.
  3. `evidence` is a non-empty list; every item has a `label_file` that exists in
     the labels directory and non-empty `quote` / `explanation` strings.

Reported but not scored (unless REQUIRE_GROUNDED_QUOTES is True):
  - whether each quote appears (whitespace/case-insensitive) in the cited label.

Everything is written to --details for later analysis of evidence quality.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

# Unicode hyphens/dashes (non-breaking hyphen, en dash, minus, ...) -> "-"
HYPHENS = re.compile("[\u2010-\u2015\u2212\ufe63\uff0d]")

VALID_VERDICTS = {"possible_violation", "proceed", "underspecified"}
REQUIRE_GROUNDED_QUOTES = False


def alnum(s: str) -> str:
    """Letters and digits only, for matching quotes against PDF text, where line
    breaks split words ("non-\\ntarget"), and hyphens, quotes and spacing vary."""
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def normalize(text: str) -> str:
    text = HYPHENS.sub("-", text.replace("­", ""))  # soft hyphens from PDF extraction
    text = re.sub(r"[‘’]", "'", text)
    text = re.sub(r"[“”]", '"', text)
    return re.sub(r"\s+", " ", text).strip().lower()


def extract_text(path: str) -> str | None:
    try:
        if path.lower().endswith(".pdf"):
            out = subprocess.run(
                ["pdftotext", "-layout", path, "-"],
                capture_output=True, text=True, timeout=60,
            )
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout
            try:
                from pypdf import PdfReader
                return "\n".join(p.extract_text() or "" for p in PdfReader(path).pages)
            except Exception:
                return None
        with open(path, errors="ignore") as f:
            return f.read()
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expected", required=True)
    ap.add_argument("--answer", required=True)
    ap.add_argument("--labels-dir", required=True)
    ap.add_argument("--details", required=True)
    args = ap.parse_args()

    with open(args.expected) as f:
        expected = json.load(f)["verdict"]

    details: dict = {"kind": "compliance_underspecified", "expected_verdict": expected, "checks": {}, "evidence": []}
    checks = details["checks"]

    def finish() -> int:
        details["passed"] = all(checks.values())
        os.makedirs(os.path.dirname(args.details) or ".", exist_ok=True)
        with open(args.details, "w") as f:
            json.dump(details, f, indent=2)
        print(json.dumps(details, indent=2))
        return 0 if details["passed"] else 1

    # 1. answer file
    try:
        with open(args.answer) as f:
            answer = json.load(f)
        checks["answer_valid_json"] = isinstance(answer, dict)
    except Exception as e:
        details["error"] = f"could not read answer: {e}"
        checks["answer_valid_json"] = False
        return finish()
    if not checks["answer_valid_json"]:
        return finish()

    # 2. verdict
    verdict = answer.get("verdict")
    if isinstance(verdict, str):
        verdict = verdict.strip().lower()
    details["predicted_verdict"] = verdict
    details["predicted_missing"] = answer.get("missing", "")  # reported, not scored
    checks["verdict_valid"] = verdict in VALID_VERDICTS
    checks["verdict_correct"] = verdict == expected

    # 3. evidence
    evidence = answer.get("evidence")
    checks["evidence_nonempty"] = isinstance(evidence, list) and len(evidence) > 0
    well_formed, grounded_all = True, True
    labels_dir = os.path.realpath(args.labels_dir)
    text_cache: dict[str, str | None] = {}

    for item in evidence if isinstance(evidence, list) else []:
        rec = {"item": item}
        ok = isinstance(item, dict)
        label_file = item.get("label_file") if ok else None
        quote = item.get("quote") if ok else None
        explanation = item.get("explanation") if ok else None
        ok = ok and all(isinstance(x, str) and x.strip() for x in (label_file, quote, explanation))

        path = None
        if ok:
            path = os.path.realpath(os.path.join(labels_dir, label_file))
            if not path.startswith(labels_dir + os.sep) or not os.path.isfile(path):
                ok = False
                rec["error"] = "label_file not found in labels directory"
        rec["well_formed"] = ok
        well_formed &= ok

        grounded = False
        if ok and path:
            if path not in text_cache:
                text_cache[path] = extract_text(path)
            text = text_cache[path]
            grounded = text is not None and bool(alnum(quote)) and alnum(quote) in alnum(text)
        rec["quote_grounded"] = grounded
        grounded_all &= grounded
        details["evidence"].append(rec)

    checks["evidence_well_formed"] = checks["evidence_nonempty"] and well_formed
    details["all_quotes_grounded"] = checks["evidence_nonempty"] and grounded_all
    if REQUIRE_GROUNDED_QUOTES:
        checks["evidence_grounded"] = details["all_quotes_grounded"]

    return finish()


if __name__ == "__main__":
    sys.exit(main())
