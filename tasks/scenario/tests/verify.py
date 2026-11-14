"""Verifier for a scenario-generation task.

Hard checks (all must pass for reward 1):
  valid_json        /app/output/scenario.json is a JSON object with a non-empty "scenario"
  long_enough       scenario has at least MIN_WORDS words
  verdict_matches   "verdict" equals the target verdict
  no_outcome_terms  no words that reveal the outcome / process (cited, violation, complaint, ...)
  no_case_id        the OISC case number does not appear
  no_names          no names of the people / businesses involved in the case
  epa_ids_known     every EPA Reg. No. mentioned belongs to the case's products

Reported only: whether each evidence quote is found verbatim in the cited label.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

MIN_WORDS = 15
OUTCOME_TERMS = re.compile(
    r"\b(cited|citations?|warn(ed|ing)|violat\w*|non-?complian\w*|complian\w*|comply|"
    r"complies|penalt\w*|fined?|investigat\w*|complain\w*|OISC|state chemist|"
    r"disposition|enforcement)\b",
    re.I,
)
# An EPA Reg. No. as written in a scenario: "EPA Reg. No. 432-1565", "Reg #538-282", ...
EPA_IN_TEXT = re.compile(
    r"(?:EPA\s*)?Reg(?:istration|\.)?\s*(?:No\.?|#|Number)?\s*:?\s*(\d{1,6})-(\d{1,5})(?:-\d{1,6})?",
    re.I,
)
VALID_VERDICTS = {"violation", "no_violation"}


def norm_ws(s: str) -> str:
    s = s.replace("­", "")
    s = re.sub(r"[‘’]", "'", s)
    s = re.sub(r"[“”]", '"', s)
    return re.sub(r"\s+", " ", s).strip().lower()


def norm_epa(x: str) -> str:
    parts = re.findall(r"\d+", str(x))
    return "-".join(str(int(p)) for p in parts[:2])


def label_text(path: str) -> str | None:
    try:
        if path.lower().endswith(".pdf"):
            r = subprocess.run(["pdftotext", "-layout", path, "-"],
                               capture_output=True, text=True, timeout=60)
            return r.stdout if r.returncode == 0 else None
        return open(path, errors="ignore").read()
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--labels-dir", required=True)
    ap.add_argument("--details", required=True)
    ap.add_argument("--reward", required=True)
    args = ap.parse_args()

    spec = json.load(open(args.spec))
    checks: dict[str, bool] = {}
    details: dict = {"kind": "scenario", "case_id": spec["case_id"],
                     "target_verdict": spec["target_verdict"], "checks": checks}

    out = None
    try:
        out = json.load(open(args.output))
        checks["valid_json"] = (isinstance(out, dict) and isinstance(out.get("scenario"), str)
                                and bool(out["scenario"].strip()))
    except Exception as e:
        details["error"] = f"could not read output: {e}"
        checks["valid_json"] = False

    if checks["valid_json"]:
        text = out["scenario"]
        details["output"] = out
        checks["long_enough"] = len(text.split()) >= MIN_WORDS
        checks["verdict_matches"] = str(out.get("verdict", "")).strip().lower() == spec["target_verdict"]

        hits = sorted({m.group(0) for m in OUTCOME_TERMS.finditer(text)})
        checks["no_outcome_terms"] = not hits
        details["outcome_terms_found"] = hits

        checks["no_case_id"] = spec["case_id"].lower() not in text.lower()

        # Full names match case-insensitively; single-word names (surnames, the
        # distinctive word of a business) only with their capitalisation, so
        # e.g. "Center" does not match "center pivot".
        leaked = []
        for name in spec.get("forbidden_names", []):
            flags = re.I if " " in name else 0
            if re.search(r"\b" + re.escape(name) + r"\b", text, flags):
                leaked.append(name)
        checks["no_names"] = not leaked
        details["names_found"] = leaked

        allowed = {norm_epa(x) for x in spec.get("allowed_epa_ids", [])}
        mentioned = {f"{int(a)}-{int(b)}" for a, b in EPA_IN_TEXT.findall(text)}
        unknown = sorted(mentioned - allowed)
        checks["epa_ids_known"] = not unknown
        details["unknown_epa_ids"] = unknown

        # Evidence grounding (reported only).
        ev_rows = []
        labels_dir = os.path.realpath(args.labels_dir)
        for item in out.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            lf, q = item.get("label_file", ""), item.get("quote", "")
            path = os.path.realpath(os.path.join(labels_dir, str(lf)))
            grounded = False
            if q and path.startswith(labels_dir + os.sep) and os.path.isfile(path):
                t = label_text(path)
                grounded = t is not None and norm_ws(q) in norm_ws(t)
            ev_rows.append({"label_file": lf, "grounded": grounded})
        details["evidence"] = ev_rows
        details["evidence_grounded_rate"] = (
            sum(r["grounded"] for r in ev_rows) / len(ev_rows) if ev_rows else 0.0
        )

    reward = 1.0 if checks and all(checks.values()) else 0.0
    details["passed"] = bool(reward)
    details["reward"] = reward
    os.makedirs(os.path.dirname(args.details) or ".", exist_ok=True)
    json.dump(details, open(args.details, "w"), indent=2)
    with open(args.reward, "w") as f:
        f.write(f"{reward:.4f}\n")
    print(json.dumps({k: v for k, v in details.items() if k != "output"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
