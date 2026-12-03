"""Build Harbor tasks for the three-way eval: possible_violation / proceed / underspecified.

Separate from build_tasks.py compliance (that benchmark and its tasks are not changed).
Uses the task template tasks/compliance_underspecified/ (a copy of tasks/compliance whose
instruction and verifier also allow "underspecified").

Items:
  underspecified   files in underspecified_from_extractions/ that pass their checks (--ids picks some)
  controls         files from counterfactuals_from_extractions/ (possible_violation and proceed),
                   so a model cannot score well by always answering "underspecified".
                   --controls-per-verdict N picks N of each verdict (fixed seed); 0 = all.

Labels: like build_tasks.py compliance, every task gets all label PDFs in pesticide-labels/.

Output:
  datasets/compliance_underspecified/<task id>/      one Harbor task per item
  datasets/compliance_underspecified.manifest.jsonl  task id, expected verdict, source file,
                                                     and for underspecified items the missing fact
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_tasks as bt  # noqa: E402

KIND = "compliance_underspecified"


def load_dir(folder: Path) -> list[dict]:
    rows = []
    for path in sorted(folder.glob("*.json")):
        rec = json.loads(path.read_text())
        if not rec.get("checks_passed"):
            continue
        full = path.resolve()
        if full.is_relative_to(ROOT):
            rec["_path"] = str(full.relative_to(ROOT))
        else:
            rec["_path"] = str(full)
        rows.append(rec)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--underspecified-dir", type=Path, default=ROOT / "underspecified_from_extractions")
    ap.add_argument("--controls-dir", type=Path, default=ROOT / "counterfactuals_from_extractions")
    ap.add_argument("--controls-per-verdict", type=int, default=40,
                    help="controls of each verdict (possible_violation, proceed); 0 = all")
    ap.add_argument("--ids", nargs="*",
                    help="only these underspecified items, e.g. PS22-0341-us01 (default: all passing)")
    ap.add_argument("--max-underspecified", type=int, default=0,
                    help="at most this many underspecified items (fixed seed); 0 = all")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--output-dir", type=Path, default=bt.DATASETS / KIND)
    ap.add_argument("--labels-dir", type=Path, default=bt.LABELS_DIR)
    args = ap.parse_args()

    if not (bt.TASKS_DIR / KIND).is_dir():
        sys.exit(f"missing task template {bt.TASKS_DIR / KIND}")

    rng = random.Random(args.seed)
    under = load_dir(args.underspecified_dir)
    if args.ids:
        wanted = set()
        for i in args.ids:
            wanted.add(i.upper())
        kept = []
        for rec in under:
            if rec["us_id"].upper() in wanted:
                kept.append(rec)
        found = set()
        for rec in kept:
            found.add(rec["us_id"].upper())
        if found != wanted:
            sys.exit(f"not found or failing checks: {sorted(wanted - found)}")
        under = kept
    if args.max_underspecified and len(under) > args.max_underspecified:
        under = sorted(rng.sample(under, args.max_underspecified), key=lambda r: r["us_id"])
    items = []
    for rec in under:
        items.append({"task_id": bt.slugify(rec["us_id"]), "scenario": rec["underspecified"]["scenario"],
                      "verdict": "underspecified", "source": rec["_path"], "case_id": rec["case_id"],
                      "missing_fact": rec["missing_fact"]})

    controls = load_dir(args.controls_dir)
    by_verdict = {"possible_violation": [], "proceed": []}
    for rec in controls:
        v = rec["counterfactual"]["verdict"]
        if v in by_verdict:
            by_verdict[v].append(rec)
    for v in ["possible_violation", "proceed"]:
        pool = by_verdict[v]
        if args.controls_per_verdict and len(pool) > args.controls_per_verdict:
            pool = rng.sample(pool, args.controls_per_verdict)
        for rec in sorted(pool, key=lambda r: r["cf_id"]):
            items.append({"task_id": bt.slugify(rec["cf_id"]), "scenario": rec["counterfactual"]["scenario"],
                          "verdict": v, "source": rec["_path"], "case_id": rec["case_id"]})

    if args.output_dir.exists():
        shutil.rmtree(args.output_dir)
    args.output_dir.mkdir(parents=True)
    manifest = args.output_dir.parent / (args.output_dir.name + ".manifest.jsonl")
    counts = {}
    with manifest.open("w") as out:
        for item in items:
            values = {"scenario": item["scenario"].strip(), "verdict": item["verdict"]}
            task_dir = bt.instantiate(KIND, item["task_id"], args.output_dir, values)
            (task_dir / "tests" / "expected.json").write_text(
                json.dumps({"verdict": item["verdict"]}, indent=2) + "\n")
            bt.copy_labels(task_dir / "environment" / "pesticide-labels", args.labels_dir)
            row = {"task_id": item["task_id"], "expected": item["verdict"], "source": item["source"],
                   "case_id": item["case_id"]}
            if "missing_fact" in item:
                row["missing_fact"] = item["missing_fact"]
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            counts[item["verdict"]] = counts.get(item["verdict"], 0) + 1
    print(f"wrote {len(items)} tasks to {args.output_dir}: {counts}")
    print(f"manifest: {manifest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
