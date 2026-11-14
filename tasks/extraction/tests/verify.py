"""Verifier for an extraction task (one OISC case record -> one JSON object).

Checks
  schema     every field from EXTRACTION_GUIDELINES.md is present, list fields are lists,
             enumerated fields use allowed values
  passages   each non-empty passage is a verbatim substring of the record
             (whitespace collapsed, case-insensitive)
  agreement  per-field agreement with the reference annotation (if /tests/reference.json exists)
               exact      case_id, date, verdict, application_violation, pesticide_type
               set        epa_id, law  (Jaccard after normalisation)
               free text  application details (1 if both not_mentioned, 0 if only one is,
                          otherwise token F1)

Reward (written to --reward, a float in [0, 1])
  0                              if the output is missing / not JSON / fails the schema
  mean field agreement           if a reference exists
  passage faithfulness rate      otherwise
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

FIELDS = [
    "case_id", "date", "verdict", "law", "pesticide_type", "epa_id",
    "application_violation", "application_date", "application_site", "location",
    "weather", "application_method", "application_rate", "equipment",
]
LIST_FIELDS = {"law", "epa_id"}
ENUMS = {
    "verdict": {"cited", "warned", "no_violation", "documentary_only", "referred_to_epa",
                "mixed", "unclear"},
    "application_violation": {"yes", "no", "unclear"},
    "pesticide_type": {"herbicide", "insecticide", "fungicide", "rodenticide", "antimicrobial",
                       "repellent", "other", "mix", "unclear", "not_mentioned"},
}
EXACT = ["case_id", "date", "verdict", "application_violation", "pesticide_type"]
SETS = ["epa_id", "law"]
FREE = ["application_date", "application_site", "location", "weather",
        "application_method", "application_rate", "equipment"]
NM = "not_mentioned"


def norm_ws(s: str) -> str:
    s = s.replace("­", "")
    s = re.sub(r"[‘’]", "'", s)
    s = re.sub(r"[“”]", '"', s)
    return re.sub(r"\s+", " ", s).strip().lower()


def norm_epa(x: str) -> str:
    parts = re.findall(r"\d+", str(x))
    return "-".join(str(int(p)) for p in parts[:2]) if parts else norm_ws(str(x))


def norm_law(x: str) -> str:
    return re.sub(r"[^a-z0-9§()]", "", str(x).lower())


def tokens(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(s).lower())


def token_f1(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return float(ta == tb)
    common = 0
    pool = list(tb)
    for t in ta:
        if t in pool:
            pool.remove(t)
            common += 1
    if common == 0:
        return 0.0
    p, r = common / len(ta), common / len(tb)
    return 2 * p * r / (p + r)


def as_list(v) -> list:
    if isinstance(v, list):
        return v
    if v in (None, "", NM):
        return []
    return [v]


def check_schema(out: dict) -> list[str]:
    errors = []
    for f in FIELDS:
        if f not in out:
            errors.append(f"missing field {f}")
        elif f"{f}-passage" not in out and f != "case_id":
            errors.append(f"missing field {f}-passage")
    for f in LIST_FIELDS:
        if f in out and not isinstance(out[f], list):
            errors.append(f"{f} must be a list")
        if f"{f}-passage" in out and not isinstance(out[f"{f}-passage"], list):
            errors.append(f"{f}-passage must be a list")
    for f, allowed in ENUMS.items():
        if f in out and str(out[f]).strip().lower() not in allowed:
            errors.append(f"{f}={out[f]!r} not in {sorted(allowed)}")
    return errors


def passage_report(out: dict, record_norm: str) -> list[dict]:
    rows = []
    for f in FIELDS:
        p = out.get(f"{f}-passage")
        for q in as_list(p) if isinstance(p, list) else [p]:
            if isinstance(q, str) and q.strip():
                rows.append({"field": f, "passage": q, "verbatim": norm_ws(q) in record_norm})
    return rows


def agreement(out: dict, ref: dict) -> dict[str, float]:
    scores = {}
    for f in EXACT:
        scores[f] = float(norm_ws(str(out.get(f, ""))) == norm_ws(str(ref.get(f, ""))))
    for f in SETS:
        n = norm_epa if f == "epa_id" else norm_law
        a = {n(x) for x in as_list(out.get(f))}
        b = {n(x) for x in as_list(ref.get(f))}
        scores[f] = 1.0 if not a and not b else len(a & b) / len(a | b)
    for f in FREE:
        a, b = str(out.get(f, NM)), str(ref.get(f, NM))
        a_nm, b_nm = norm_ws(a) == NM, norm_ws(b) == NM
        scores[f] = 1.0 if a_nm and b_nm else 0.0 if a_nm != b_nm else token_f1(a, b)
    return scores


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--record", required=True)
    ap.add_argument("--reference")
    ap.add_argument("--details", required=True)
    ap.add_argument("--reward", required=True)
    args = ap.parse_args()

    details: dict = {"kind": "extraction"}
    reward = 0.0
    try:
        with open(args.output) as f:
            out = json.load(f)
        if isinstance(out, list) and len(out) == 1:
            out = out[0]
        if not isinstance(out, dict):
            raise ValueError("output is not a JSON object")
    except Exception as e:
        details["error"] = f"could not read output: {e}"
        out = None

    if out is not None:
        details["output"] = out
        details["schema_errors"] = check_schema(out)
        record_norm = norm_ws(open(args.record, errors="ignore").read())
        passages = passage_report(out, record_norm)
        details["passages"] = passages
        details["passage_faithfulness"] = (
            sum(p["verbatim"] for p in passages) / len(passages) if passages else 0.0
        )
        if args.reference and os.path.isfile(args.reference):
            ref = json.load(open(args.reference))
            scores = agreement(out, ref)
            details["field_agreement"] = scores
            details["mean_agreement"] = sum(scores.values()) / len(scores)
            details["disagreements"] = {
                f: {"output": out.get(f), "reference": ref.get(f)}
                for f, s in scores.items() if s < 1.0
            }
        if not details["schema_errors"]:
            reward = details.get("mean_agreement", details["passage_faithfulness"])

    details["reward"] = reward
    os.makedirs(os.path.dirname(args.details) or ".", exist_ok=True)
    with open(args.details, "w") as f:
        json.dump(details, f, indent=2)
    with open(args.reward, "w") as f:
        f.write(f"{reward:.4f}\n")
    print(json.dumps({k: v for k, v in details.items() if k not in ("output", "passages")}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
