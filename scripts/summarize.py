"""Summarize a Harbor job directory for the pesticide-compliance tasks.

Usage: python scripts/summarize.py jobs/<job_name> [--csv out.csv]

Reads each trial's verifier/reward.txt and verifier/details.json (written by
task-template/tests/verify.py) and reports accuracy, a confusion matrix, and how
often the cited evidence quotes were found verbatim in the labels.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path


def task_name(trial_dir: Path) -> str:
    result = trial_dir / "result.json"
    if result.is_file():
        try:
            data = json.loads(result.read_text())
            for key in ("task_name", "task_id"):
                if isinstance(data.get(key), str):
                    return data[key]
        except Exception:
            pass
    return trial_dir.name.split("__")[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("job_dir", type=Path)
    ap.add_argument("--csv", type=Path, help="write per-trial rows to this CSV")
    args = ap.parse_args()

    if not args.job_dir.is_dir():
        sys.exit(f"job dir not found: {args.job_dir}")

    # A trial dir is any dir containing verifier/ (reward.txt or details.json).
    trial_dirs = sorted({
        p.parent.parent for pat in ("verifier/reward.txt", "verifier/details.json")
        for p in args.job_dir.rglob(pat)
    })
    if not trial_dirs:
        print(f"no verifier output under {args.job_dir}")
        return 1

    rows = []
    for t in trial_dirs:
        reward_file = t / "verifier" / "reward.txt"
        details_file = t / "verifier" / "details.json"
        reward = float(reward_file.read_text().strip()) if reward_file.is_file() else 0.0
        details = json.loads(details_file.read_text()) if details_file.is_file() else {}
        checks = details.get("checks", {})
        rows.append({
            "task": task_name(t),
            "trial": t.name,
            "reward": reward,
            "expected": details.get("expected_verdict"),
            "predicted": details.get("predicted_verdict"),
            "verdict_correct": checks.get("verdict_correct", False),
            "evidence_well_formed": checks.get("evidence_well_formed", False),
            "quotes_grounded": details.get("all_quotes_grounded", False),
            "n_evidence": len(details.get("evidence", [])),
            "error": details.get("error", "" if details else "no details.json (agent/verifier error?)"),
        })

    n = len(rows)
    mean = lambda k: sum(float(r[k]) for r in rows) / n
    print(f"job: {args.job_dir}")
    print(f"trials:              {n}")
    print(f"reward (mean):       {mean('reward'):.3f}")
    print(f"verdict accuracy:    {mean('verdict_correct'):.3f}")
    print(f"evidence well-formed:{mean('evidence_well_formed'):.3f}")
    print(f"quotes grounded:     {mean('quotes_grounded'):.3f}")

    cm = Counter((r["expected"], r["predicted"]) for r in rows)
    labels = ["violation", "no_violation"]
    print("\nconfusion (rows=expected, cols=predicted):")
    print(f"{'':>14}" + "".join(f"{c:>14}" for c in labels + ['other/none']))
    for e in labels:
        other = sum(v for (ee, p), v in cm.items() if ee == e and p not in labels)
        print(f"{e:>14}" + "".join(f"{cm[(e, p)]:>14}" for p in labels) + f"{other:>14}")

    failed = [r for r in rows if r["reward"] < 1]
    if failed:
        print(f"\nfailed trials ({len(failed)}):")
        for r in failed:
            why = r["error"] or ("wrong verdict" if not r["verdict_correct"] else "bad evidence")
            print(f"  {r['trial']}: expected={r['expected']} predicted={r['predicted']} ({why})")

    if args.csv:
        with args.csv.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"\nwrote {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
