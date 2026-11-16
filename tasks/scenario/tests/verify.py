"""Verifier for a scenario-generation task.

The agent writes /app/output/scenario.json with a pair of items:
  {"items": [{"variant": "case", "scenario", "verdict", "constructed", "evidence"},
             {"variant": "twin", "scenario", "verdict", "change", "constructed", "evidence"}]}
(or {"skip_reason": ...}; the twin alone may be {"variant": "twin", "skip_reason": ...}).

Hard checks, per item (all must pass for the item to score):
  present           the item exists with a non-empty "scenario"
  long_enough       at least MIN_WORDS words
  verdict_matches   "verdict" equals the spec's target (case) / twin verdict
  no_outcome_terms  no words that reveal an outcome / process (cited, violation, complaint, ...)
  no_exact_date     no day-and-year dates or years (season / month only)
  no_road_numbers   no route numbers (SR 2, US-41, County Road 300 N, ...)
  no_case_id        the OISC case number does not appear
  no_names          no names of the people / businesses in the record
  no_places         no town / county words from the extraction's location
  epa_ids_known     every EPA Reg. No. mentioned belongs to the case's products
  has_change        twin only: "change" describes what was changed

Rubric judge (tests/judge.py, criteria in tests/rubric.md): an LLM scores each item 0/1/2
on faithful, complete, neutral, derivable, evidence, anonymous (+ minimal_change for the
twin). Reported only: whether each evidence quote is found in the cited label.

Item score: 0 if a hard check fails or the judge errored; else the mean rubric score / 2
(1 if the judge is off). An item is *passed* if its hard checks pass and no rubric
criterion scored 0. Reward = mean item score over the items present (a twin skipped with
a reason is left out; a missing twin counts 0).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import judge as rubric_judge  # noqa: E402

# Unicode hyphens/dashes (non-breaking hyphen, en dash, minus, ...) -> "-"
HYPHENS = re.compile("[‐-―−﹣－]")

MIN_WORDS = 40
OUTCOME_TERMS = re.compile(
    r"\b(cited|citations?|warn(ed|ing)|violat\w*|non-?complian\w*|complian\w*|comply|"
    r"complies|penalt\w*|fined?|investigat\w*|inspector|complain\w*|OISC|state chemist|"
    r"disposition|enforcement|(?:in|from|per) the (?:case )?(?:record|report|file))\b",
    re.I,
)
MONTHS = (r"(?:january|february|march|april|may|june|july|august|september|october|"
          r"november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\.?")
EXACT_DATE = re.compile(
    rf"\b{MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?\b|\b\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?\b|\b(?:19|20)\d{{2}}\b",
    re.I,
)
_NOT_A_MEASURE = r"(?!\s*(?:ft|feet|foot|'|mph|miles?|mi\b|yards?|acres?|%|°|minutes?|hours?))"
ROAD_NUMBER = re.compile(
    r"(?:\b(?:SR|US|I|IN|CR)[\s-]?\d+\b"                      # abbreviations: case-sensitive
    r"|\b(?i:state\s+road|state\s+route|highway|hwy|interstate|county\s+road|route)"
    r"[\s#-]*\d+\b)" + _NOT_A_MEASURE
)
# An EPA Reg. No. as written in a scenario: "EPA Reg. No. 432-1565", "Reg #538-282", ...
EPA_IN_TEXT = re.compile(
    r"(?:EPA\s*)?Reg(?:istration|\.)?\s*(?:No\.?|#|Number)?\s*:?\s*(\d{1,6})-(\d{1,5})(?:-\d{1,6})?",
    re.I,
)


def alnum(s: str) -> str:
    """Letters and digits only, for matching quotes against PDF text, where line
    breaks split words ("non-\\ntarget"), and hyphens, quotes and spacing vary."""
    # NFKC first: label PDFs use ligatures (\ufb02 "fl", \ufb01 "fi") that a typed quote spells out.
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKC", str(s)).lower())


def norm_epa(x: str) -> str:
    parts = re.findall(r"\d+", str(x))
    return "-".join(str(int(p)) for p in parts[:2])


def label_text(path: str, layout: bool = True) -> str | None:
    """Label text. PDFs: `pdftotext -layout` (keeps tables together but interleaves
    columns) or, with layout=False, the default reading order (keeps a column's
    sentences together)."""
    try:
        if path.lower().endswith(".pdf"):
            r = subprocess.run(["pdftotext", *(["-layout"] if layout else []), path, "-"],
                               capture_output=True, text=True, timeout=60)
            return r.stdout if r.returncode == 0 else None
        return open(path, errors="ignore").read()
    except Exception:
        return None


def word_hits(words: list[str], text: str) -> list[str]:
    """Full names match case-insensitively; single words (surnames, the distinctive word of
    a business, town names) only with their capitalisation, so e.g. "Center" does not
    match "center pivot"."""
    hits = []
    for w in words:
        flags = re.I if " " in w else 0
        if re.search(r"\b" + re.escape(w) + r"\b", text, flags):
            hits.append(w)
    return hits


def check_item(item, variant: str, target: str, spec: dict, match_text: dict) -> dict:
    """Hard checks and evidence grounding for one item."""
    checks: dict[str, bool] = {}
    res: dict = {"variant": variant, "target_verdict": target, "checks": checks}
    checks["present"] = (isinstance(item, dict) and isinstance(item.get("scenario"), str)
                         and bool(item["scenario"].strip()))
    if not checks["present"]:
        return res
    text = HYPHENS.sub("-", item["scenario"])
    checks["long_enough"] = len(text.split()) >= MIN_WORDS
    checks["verdict_matches"] = str(item.get("verdict", "")).strip().lower() == target

    res["outcome_terms_found"] = sorted({m.group(0) for m in OUTCOME_TERMS.finditer(text)})
    checks["no_outcome_terms"] = not res["outcome_terms_found"]
    res["dates_found"] = sorted({m.group(0) for m in EXACT_DATE.finditer(text)})
    checks["no_exact_date"] = not res["dates_found"]
    res["road_numbers_found"] = sorted({m.group(0) for m in ROAD_NUMBER.finditer(text)})
    checks["no_road_numbers"] = not res["road_numbers_found"]
    checks["no_case_id"] = spec["case_id"].lower() not in text.lower()
    res["names_found"] = word_hits(spec.get("forbidden_names", []), text)
    checks["no_names"] = not res["names_found"]
    res["places_found"] = word_hits(spec.get("forbidden_places", []), text)
    checks["no_places"] = not res["places_found"]

    allowed = {norm_epa(x) for x in spec.get("allowed_epa_ids", [])}
    mentioned = {f"{int(a)}-{int(b)}" for a, b in EPA_IN_TEXT.findall(text)}
    res["unknown_epa_ids"] = sorted(mentioned - allowed)
    checks["epa_ids_known"] = not res["unknown_epa_ids"]
    if variant == "twin":
        checks["has_change"] = bool(str(item.get("change") or "").strip())

    rows = []
    for ev in item.get("evidence") or []:
        if isinstance(ev, dict):
            q = ev.get("quote", "")
            t = match_text.get(os.path.basename(str(ev.get("label_file", ""))))
            rows.append({"label_file": ev.get("label_file", ""),
                         "grounded": bool(alnum(q)) and t is not None and alnum(q) in t})
    res["evidence"] = rows
    res["evidence_grounded_rate"] = sum(r["grounded"] for r in rows) / len(rows) if rows else 0.0
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--labels-dir", required=True)
    ap.add_argument("--record", help="case record (for the judge)")
    ap.add_argument("--extraction", help="extraction seed (for the judge)")
    ap.add_argument("--rubric", help="rubric markdown (for the judge)")
    ap.add_argument("--guidelines", help="scenario guidelines markdown (for the judge)")
    ap.add_argument("--details", required=True)
    ap.add_argument("--reward", required=True)
    args = ap.parse_args()

    spec = json.load(open(args.spec))
    targets = {"case": spec["target_verdict"], "twin": spec["twin_verdict"]}
    details: dict = {"kind": "scenario", "case_id": spec["case_id"],
                     "target_verdict": spec["target_verdict"],
                     "twin_verdict": spec["twin_verdict"], "items": {}}

    out = None
    try:
        out = json.load(open(args.output))
        if not isinstance(out, dict):
            raise ValueError("output is not a JSON object")
        details["output"] = out
    except Exception as e:
        details["error"] = f"could not read output: {e}"

    reward = 0.0
    if out is not None and str(out.get("skip_reason") or "").strip() and not out.get("items"):
        details["skip_reason"] = str(out["skip_reason"]).strip()
    elif out is not None:
        labels_dir = os.path.realpath(args.labels_dir)
        labels, match_text = {}, {}
        for name in sorted(os.listdir(labels_dir)) if os.path.isdir(labels_dir) else []:
            if not name.startswith("."):
                t = label_text(os.path.join(labels_dir, name))
                if t is not None:
                    labels[name] = t
                    # quotes are matched against both text layouts
                    raw = label_text(os.path.join(labels_dir, name), layout=False) or ""
                    match_text[name] = alnum(t) + "|" + alnum(raw)
        items = {}
        for it in out.get("items") or []:
            if isinstance(it, dict) and it.get("variant") in targets:
                items.setdefault(it["variant"], it)

        read = lambda p: open(p, errors="ignore").read() if p and os.path.isfile(p) else ""
        context = {"record": read(args.record), "extraction": read(args.extraction),
                   "rubric": read(args.rubric), "guidelines": read(args.guidelines)}
        scores = []
        for variant, target in targets.items():
            item = items.get(variant)
            if variant == "twin" and isinstance(item, dict) and str(item.get("skip_reason") or "").strip() \
                    and not item.get("scenario"):
                details["items"][variant] = {"variant": variant, "skip_reason": item["skip_reason"],
                                             "passed": False}
                continue
            res = check_item(item, variant, target, spec, match_text)
            hard = all(res["checks"].values())
            res["hard_checks_passed"] = hard
            score, passed = float(hard), hard
            if res["checks"]["present"] and context["rubric"]:
                j = rubric_judge.judge(output=item, variant=variant, target=target,
                                       other=items.get("case") if variant == "twin" else None,
                                       labels=labels, grounding=res.get("evidence"), **context)
                res["judge"] = j
                if "scores" in j:
                    res["rubric"] = {c: v["score"] for c, v in j["scores"].items()}
                    score = j["mean"] if hard else 0.0
                    passed = hard and j["min"] >= 1
                elif "error" in j:
                    score, passed = 0.0, False
            res["score"], res["passed"] = score, passed
            details["items"][variant] = res
            scores.append(score)
        reward = sum(scores) / len(scores) if scores else 0.0

    details["passed"] = any(r.get("passed") for r in details["items"].values())
    details["reward"] = reward
    os.makedirs(os.path.dirname(args.details) or ".", exist_ok=True)
    json.dump(details, open(args.details, "w"), indent=2)
    with open(args.reward, "w") as f:
        f.write(f"{reward:.4f}\n")
    print(json.dumps({k: v for k, v in details.items() if k != "output"}, indent=2)[:6000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
