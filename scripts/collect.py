"""Collect agent outputs from a Harbor job into the JSONL the next stage consumes.

  extraction job -> <job>/extractions.jsonl   (input to: build_tasks.py scenario --extractions)
  scenario job   -> <job>/scenarios.jsonl     (input to: build_tasks.py compliance --scenarios)

With several attempts per task, the highest-reward attempt is kept.

Usage:
  python scripts/collect.py jobs/<job> --kind extraction [--out FILE] [--min-reward 0]
  python scripts/collect.py jobs/<job> --kind scenario   [--out FILE] [--include-failed]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

OUTPUT_FILE = {"extraction": "extraction.json", "scenario": "scenario.json"}


def trials(job: Path, filename: str):
    for details in sorted(job.rglob("verifier/details.json")):
        trial = details.parent.parent
        out = trial / "artifacts" / "app" / "output" / filename
        reward_file = trial / "verifier" / "reward.txt"
        try:
            reward = float(reward_file.read_text().strip())
        except Exception:
            reward = 0.0
        yield trial, json.loads(details.read_text()), out, reward


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job_dir", type=Path)
    ap.add_argument("--kind", choices=list(OUTPUT_FILE), required=True)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--min-reward", type=float, default=0.0,
                    help="extraction: drop outputs scoring below this (schema failures score 0)")
    ap.add_argument("--include-failed", action="store_true",
                    help="scenario: keep scenarios that failed the verifier checks")
    args = ap.parse_args()

    best: dict[str, tuple[float, dict]] = {}
    dropped = 0
    for trial, details, out_path, reward in trials(args.job_dir, OUTPUT_FILE[args.kind]):
        task = trial.name.split("__")[0]
        if not out_path.is_file():
            dropped += 1
            continue
        try:
            out = json.loads(out_path.read_text())
        except Exception:
            dropped += 1
            continue

        if args.kind == "extraction":
            if details.get("schema_errors") or reward < args.min_reward:
                dropped += 1
                continue
            row = out
            key = out.get("case_id") or task
        else:
            if not args.include_failed and not details.get("passed"):
                dropped += 1
                continue
            case_id = details.get("case_id", task)
            row = {
                "id": case_id,
                "scenario": out.get("scenario", ""),
                "verdict": out.get("verdict", details.get("target_verdict")),
                "evidence": out.get("evidence", []),
                "source_case": case_id,
                "checks_passed": bool(details.get("passed")),
            }
            key = case_id

        if key not in best or reward > best[key][0]:
            best[key] = (reward, row)

    out_file = args.out or args.job_dir / f"{args.kind}s.jsonl"
    with out_file.open("w") as f:
        for key in sorted(best):
            f.write(json.dumps(best[key][1], ensure_ascii=False) + "\n")
    print(f"collected {len(best)} {args.kind}s -> {out_file} ({dropped} trial outputs dropped)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
