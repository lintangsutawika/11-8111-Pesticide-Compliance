"""Compare a baseline set of scenarios with the benchmark's scenarios/ pair files.

Both sets are run through the scenario verifier's hard checks (tasks/scenario/tests/verify.py),
with the same spec build_tasks.py would give each case (allowed EPA numbers, forbidden names and
places). The baseline's verdict is also compared with the verdict the record supports
(build_tasks.scenario_target on the reference annotation).

No LLM is called: the rubric judge and the evidence check need label PDFs and an API key.

Baseline format (JSONL, one object per scenario):
  {"case_id": "PS24-0270", "scenario": "...", "verdict": "Not comply", "model": "...", ...}

Usage:
  python3 scripts/compare_baseline.py data/baselines/gemma3_scenarios.jsonl [--out report.json]
"""

from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tasks" / "scenario" / "tests"))
import build_tasks as bt  # noqa: E402
from verify import check_item  # noqa: E402

# Checks that apply to a single scenario text, whoever wrote it.
TEXT_CHECKS = ["long_enough", "no_outcome_terms", "no_exact_date", "no_road_numbers",
               "no_case_id", "no_names", "no_places", "epa_ids_known"]


def spec_for(case_id: str, ann: dict) -> dict:
    record = (ROOT / "data" / "cases" / f"{case_id}.txt").read_text(errors="ignore")
    return {"case_id": case_id,
            "allowed_epa_ids": ann.get("epa_id") or [],
            "forbidden_names": bt.forbidden_names(record),
            "forbidden_places": bt.forbidden_places(ann)}


def run(items: list[tuple[str, dict]], anns: dict) -> list[dict]:
    rows = []
    for case_id, item in items:
        ann = anns.get(case_id)
        if ann is None:
            continue
        res = check_item(item, "case", "", spec_for(case_id, ann), {})
        checks = {k: res["checks"][k] for k in TEXT_CHECKS}
        rows.append({"case_id": case_id, "checks": checks, "all_pass": all(checks.values()),
                     "found": {k: res[k] for k in ("outcome_terms_found", "dates_found",
                                                   "road_numbers_found", "names_found",
                                                   "places_found", "unknown_epa_ids") if res.get(k)}})
    return rows


def rates(rows: list[dict]) -> dict:
    n = len(rows) or 1
    out = {k: sum(r["checks"][k] for r in rows) / n for k in TEXT_CHECKS}
    out["all_pass"] = sum(r["all_pass"] for r in rows) / n
    out["n"] = len(rows)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("baseline")
    ap.add_argument("--scenarios", default=str(ROOT / "scenarios"))
    ap.add_argument("--annotations", default=str(ROOT / "data" / "annotations.jsonl"))
    ap.add_argument("--out", help="write per-item results as JSON")
    a = ap.parse_args()

    anns = {r["case_id"]: r for r in bt.read_jsonl(Path(a.annotations))}
    base = [json.loads(l) for l in open(a.baseline) if l.strip()]
    bench = {}
    for f in sorted(glob.glob(os.path.join(a.scenarios, "*.json"))):
        d = json.load(open(f))
        for it in d.get("items", []):
            if it.get("variant") == "case":
                bench[d.get("source_case", d["pair_id"])] = it

    overlap = sorted({b["case_id"] for b in base} & set(bench))
    base_all = run([(b["case_id"], b) for b in base], anns)
    base_ov = [r for r in base_all if r["case_id"] in overlap]
    bench_ov = run([(c, bench[c]) for c in overlap], anns)

    # Verdicts: baseline label vs what the record supports.
    verdicts = collections.Counter()
    disagree = []
    for b in base:
        ann = anns.get(b["case_id"])
        target = bt.scenario_target(ann, "all") if ann else None
        try:
            got = bt.normalize_verdict(b["verdict"])
        except ValueError:
            got = None
        if target is None:
            verdicts["record_unclear"] += 1
        elif got == target:
            verdicts["agree"] += 1
        else:
            verdicts["disagree"] += 1
            disagree.append({"case_id": b["case_id"], "baseline": b["verdict"], "record": target})

    report = {"baseline_all": rates(base_all), "baseline_overlap": rates(base_ov),
              "benchmark_overlap": rates(bench_ov), "overlap_cases": overlap,
              "verdicts": dict(verdicts), "verdict_disagreements": disagree,
              "items": {"baseline": base_all, "benchmark": bench_ov}}

    w = max(len(k) for k in TEXT_CHECKS) + 2
    print(f"{'check':{w}s} {'baseline (all)':>15s} {'baseline (overlap)':>19s} {'benchmark (overlap)':>20s}")
    for k in TEXT_CHECKS + ["all_pass"]:
        print(f"{k:{w}s} {report['baseline_all'][k]:15.0%} {report['baseline_overlap'][k]:19.0%} "
              f"{report['benchmark_overlap'][k]:20.0%}")
    print(f"{'n':{w}s} {report['baseline_all']['n']:15d} {report['baseline_overlap']['n']:19d} "
          f"{report['benchmark_overlap']['n']:20d}")
    print(f"\nbaseline verdict vs record: {dict(verdicts)}")
    if a.out:
        json.dump(report, open(a.out, "w"), indent=2)
        print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
