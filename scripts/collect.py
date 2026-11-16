"""Collect agent outputs from a Harbor job into the JSONL the next stage consumes.

  extraction job -> <job>/extractions.jsonl   (input to: build_tasks.py scenario --extractions)
  scenario job   -> <job>/scenarios.jsonl     (input to: build_tasks.py compliance --scenarios)
                    one row per passed item: <case> (case item) and <case>-twin
                    --to-dir scenarios/: also one file per pair, scenarios/<case>.json, with
                    a "review" block for the human check. Files whose review status is not
                    "pending" are never overwritten.

With several attempts per task, the highest-reward attempt is kept.

Usage:
  python scripts/collect.py jobs/<job> --kind extraction [--out FILE] [--min-reward 0]
  python scripts/collect.py jobs/<job> --kind scenario   [--out FILE] [--include-failed] [--pairs-only]
                                                         [--to-dir scenarios]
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


def write_pair_files(out_dir: Path, rows: list[dict], job: str) -> None:
    """One file per pair (case item + twin), for review. A file a reviewer has touched
    (review.status other than "pending") is left alone."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pairs: dict[str, list[dict]] = {}
    for row in rows:
        pairs.setdefault(row["pair_id"], []).append(row)
    written = kept = 0
    for pair_id, items in sorted(pairs.items()):
        path = out_dir / f"{pair_id}.json"
        if path.exists():
            try:
                status = json.loads(path.read_text()).get("review", {}).get("status", "pending")
            except Exception:
                status = "unreadable"
            if status != "pending":
                kept += 1
                continue
        items.sort(key=lambda r: r["variant"] != "case")  # case first, then twin
        doc = {
            "pair_id": pair_id,
            "source_case": items[0].get("source_case", pair_id),
            "job": job,
            "review": {"status": "pending", "reviewer": "", "notes": ""},
            "items": [{k: v for k, v in it.items() if k not in ("pair_id", "source_case")}
                      for it in items],
        }
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
        written += 1
    print(f"wrote {written} pair files to {out_dir}"
          + (f" ({kept} already reviewed, left unchanged)" if kept else ""))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job_dir", type=Path)
    ap.add_argument("--kind", choices=list(OUTPUT_FILE), required=True)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--min-reward", type=float, default=0.0,
                    help="extraction: drop outputs scoring below this (schema failures score 0)")
    ap.add_argument("--include-failed", action="store_true",
                    help="scenario: keep items that failed the checks or the rubric")
    ap.add_argument("--pairs-only", action="store_true",
                    help="scenario: keep a case only if both its case item and twin are kept")
    ap.add_argument("--to-dir", type=Path,
                    help="scenario: also write one <pair_id>.json per pair into this directory")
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
            # One row per passed item; the twin's id is <case>-twin.
            case_id = details.get("case_id", task)
            items = {it.get("variant"): it for it in out.get("items") or [] if isinstance(it, dict)}
            for variant, res in (details.get("items") or {}).items():
                it = items.get(variant) or {}
                if not it.get("scenario") or not (args.include_failed or res.get("passed")):
                    dropped += 1
                    continue
                rid = case_id if variant == "case" else f"{case_id}-twin"
                row = {
                    "id": rid,
                    "scenario": it["scenario"],
                    "verdict": it.get("verdict", res.get("target_verdict")),
                    "evidence": it.get("evidence", []),
                    "variant": variant,
                    "pair_id": case_id,
                    "source_case": case_id,
                    "constructed": it.get("constructed", []),
                    "change": it.get("change", ""),
                    "rubric": res.get("rubric"),
                    "checks_passed": bool(res.get("passed")),
                }
                if rid not in best or res.get("score", 0) > best[rid][0]:
                    best[rid] = (res.get("score", 0), row)
            continue

        if key not in best or reward > best[key][0]:
            best[key] = (reward, row)

    if args.kind == "scenario" and args.pairs_only:
        pairs = {k for k in best if not k.endswith("-twin") and f"{k}-twin" in best}
        unpaired = [k for k in best if (k[:-5] if k.endswith("-twin") else k) not in pairs]
        for k in unpaired:
            del best[k]
        dropped += len(unpaired)

    out_file = args.out or args.job_dir / f"{args.kind}s.jsonl"
    with out_file.open("w") as f:
        for key in sorted(best):
            f.write(json.dumps(best[key][1], ensure_ascii=False) + "\n")
    print(f"collected {len(best)} {args.kind}s -> {out_file} ({dropped} trial outputs dropped)")
    if args.kind == "scenario" and args.to_dir:
        write_pair_files(args.to_dir, [row for _, row in best.values()], args.job_dir.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
