"""Summarize a Harbor job (compliance, extraction or scenario tasks).

Usage: python scripts/summarize.py jobs/<job_name> [--csv out.csv]

Reads each trial's verifier/reward.txt and verifier/details.json (written by
tasks/<kind>/tests/verify.py; the "kind" field selects the report).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


def load_trials(job: Path) -> list[dict]:
    trial_dirs = sorted({
        p.parent.parent for pat in ("verifier/reward.txt", "verifier/details.json")
        for p in job.rglob(pat)
    })
    rows = []
    for t in trial_dirs:
        rf, df = t / "verifier" / "reward.txt", t / "verifier" / "details.json"
        try:
            reward = float(rf.read_text().strip())
        except Exception:
            reward = 0.0
        details = json.loads(df.read_text()) if df.is_file() else {}
        rows.append({"trial": t.name, "task": t.name.split("__")[0],
                     "reward": reward, "details": details})
    return rows


def mean(xs) -> float:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else 0.0


def report_compliance(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        d = r["details"]
        c = d.get("checks", {})
        out.append({"trial": r["trial"], "reward": r["reward"],
                    "expected": d.get("expected_verdict"), "predicted": d.get("predicted_verdict"),
                    "verdict_correct": c.get("verdict_correct", False),
                    "evidence_well_formed": c.get("evidence_well_formed", False),
                    "quotes_grounded": d.get("all_quotes_grounded", False),
                    "error": d.get("error", "")})
    print(f"verdict accuracy:     {mean(float(x['verdict_correct']) for x in out):.3f}")
    print(f"evidence well-formed: {mean(float(x['evidence_well_formed']) for x in out):.3f}")
    print(f"quotes grounded:      {mean(float(x['quotes_grounded']) for x in out):.3f}")
    cm = Counter((x["expected"], x["predicted"]) for x in out)
    labels = ["possible_violation", "proceed"]
    print("\nconfusion (rows=expected, cols=predicted):")
    print(f"{'':>20}" + "".join(f"{c:>20}" for c in labels + ["other/none"]))
    for e in labels:
        other = sum(v for (ee, p), v in cm.items() if ee == e and p not in labels)
        print(f"{e:>20}" + "".join(f"{cm[(e, p)]:>20}" for p in labels) + f"{other:>20}")
    return out


def report_extraction(rows: list[dict]) -> list[dict]:
    out = []
    field_scores = defaultdict(list)
    for r in rows:
        d = r["details"]
        for f, s in (d.get("field_agreement") or {}).items():
            field_scores[f].append(s)
        out.append({"trial": r["trial"], "reward": r["reward"],
                    "case_id": (d.get("output") or {}).get("case_id", r["task"]),
                    "schema_ok": not d.get("schema_errors") and "error" not in d,
                    "passage_faithfulness": d.get("passage_faithfulness", 0.0),
                    "mean_agreement": d.get("mean_agreement", ""),
                    "disagreements": ";".join(sorted(d.get("disagreements") or {})),
                    "error": d.get("error", "") or "; ".join(d.get("schema_errors") or [])})
    print(f"valid output (schema ok): {mean(float(x['schema_ok']) for x in out):.3f}")
    print(f"passage faithfulness:     {mean(x['passage_faithfulness'] for x in out):.3f}")
    if field_scores:
        print("\nagreement with reference annotation, per field:")
        for f, s in sorted(field_scores.items(), key=lambda kv: mean(kv[1])):
            print(f"  {f:<24} {mean(s):.3f}")
    return out


def report_scenario(rows: list[dict]) -> list[dict]:
    """One table row per item (case / twin) per trial."""
    out = []
    fails, rubric = Counter(), defaultdict(list)
    skipped = Counter()
    for r in rows:
        d = r["details"]
        if d.get("skip_reason") or d.get("error"):
            skipped["whole case" if d.get("skip_reason") else "error"] += 1
            out.append({"trial": r["trial"], "reward": r["reward"], "case_id": d.get("case_id"),
                        "variant": "", "passed": False, "failed_checks": "", "rubric": "",
                        "evidence_grounded_rate": 0.0,
                        "error": d.get("skip_reason") or d.get("error", "")})
            continue
        for variant, it in (d.get("items") or {}).items():
            if it.get("skip_reason"):
                skipped[variant] += 1
            checks = it.get("checks", {})
            fails.update(f"{variant}.{k}" for k, v in checks.items() if not v)
            for c, v in (it.get("rubric") or {}).items():
                rubric[(variant, c)].append(v)
            j = it.get("judge") or {}
            out.append({"trial": r["trial"], "reward": r["reward"], "case_id": d.get("case_id"),
                        "variant": variant, "passed": it.get("passed", False),
                        "failed_checks": ";".join(k for k, v in checks.items() if not v),
                        "rubric": ";".join(f"{c}={v}" for c, v in (it.get("rubric") or {}).items()),
                        "evidence_grounded_rate": it.get("evidence_grounded_rate", 0.0),
                        "error": it.get("skip_reason") or j.get("error", "")})
    items = [x for x in out if x["variant"]]
    print(f"items passing checks + rubric: {sum(x['passed'] for x in items)}/{len(items)}")
    print(f"evidence grounded (mean):      {mean(x['evidence_grounded_rate'] for x in items):.3f}")
    if skipped:
        print("skipped: " + ", ".join(f"{k}={v}" for k, v in skipped.items()))
    if rubric:
        print("\nrubric means (0-2):")
        for (variant, c), v in sorted(rubric.items()):
            print(f"  {variant:<5} {c:<16} {mean(v):.2f}")
    if fails:
        print("\nfailed checks:")
        for k, v in fails.most_common():
            print(f"  {k:<26} {v}")
    return out


REPORTS = {"compliance": report_compliance, "extraction": report_extraction,
           "scenario": report_scenario}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("job_dir", type=Path)
    ap.add_argument("--csv", type=Path)
    args = ap.parse_args()
    if not args.job_dir.is_dir():
        sys.exit(f"job dir not found: {args.job_dir}")

    rows = load_trials(args.job_dir)
    if not rows:
        print(f"no verifier output under {args.job_dir}")
        return 1
    kinds = Counter(r["details"].get("kind", "compliance") for r in rows if r["details"])
    kind = kinds.most_common(1)[0][0] if kinds else "compliance"

    print(f"job:    {args.job_dir}")
    print(f"kind:   {kind}")
    print(f"trials: {len(rows)}")
    print(f"reward (mean): {mean(r['reward'] for r in rows):.3f}\n")
    table = REPORTS[kind](rows)

    failed = [(r, t) for r, t in zip(rows, table) if r["reward"] < 1]
    if failed:
        print(f"\ntrials with reward < 1 ({len(failed)}):")
        for r, t in failed[:30]:
            why = (t.get("error") or t.get("failed_checks") or t.get("disagreements")
                   or t.get("rubric") or "")
            print(f"  {r['trial']}: reward={r['reward']:.2f} {why}"[:200])

    if args.csv:
        with args.csv.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(table[0]))
            w.writeheader()
            w.writerows(table)
        print(f"\nwrote {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
