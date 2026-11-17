"""Grade the same scenario outputs with several judge models and compare them.

For every finished case in a writer job (jobs/<job>/<id>__final), runs the task's
verifier once per judge model on the same final output, saving
jobs/<job>/.judges/<model>/<id>/details.json (cached: existing results are reused).
Then reports, per judge pair, how often they agree:

  - item pass/fail (hard checks + no rubric score of 0), with Cohen's kappa
  - per-criterion mean score, exact agreement and mean absolute difference
  - the items they disagree on, with each judge's lowest-scoring reasons

Usage:
  python scripts/compare_judges.py jobs/scenario-writer-all \
      --models azure_ai/DeepSeek-V4.1-Flash gpt-5.5 [--tasks datasets/scenario] [-n 6]
      [--report jobs/<job>/judge-comparison.md]
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import itertools
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from write_scenarios import load_env  # noqa: E402

CRITERIA = ["faithful", "complete", "neutral", "derivable", "evidence", "anonymous", "minimal_change"]


def grade(task: Path, output: Path, model: str, out_dir: Path) -> dict:
    details = out_dir / "details.json"
    if details.is_file():
        return json.loads(details.read_text())
    out_dir.mkdir(parents=True, exist_ok=True)
    t = task / "tests"
    env = {**os.environ, "JUDGE": "on", "JUDGE_MODEL": model, "JUDGE_FALLBACK_MODEL": "none"}
    cmd = [sys.executable, str(t / "verify.py"), "--output", str(output),
           "--spec", str(t / "spec.json"),
           "--labels-dir", str(task / "environment" / "pesticide-labels"),
           "--record", str(t / "record.txt"), "--extraction", str(t / "extraction.json"),
           "--rubric", str(t / "rubric.md"), "--guidelines", str(t / "guidelines.md"),
           "--details", str(details), "--reward", str(out_dir / "reward.txt")]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, env=env)
    if r.returncode != 0 or not details.is_file():
        return {"error": r.stderr[-500:]}
    return json.loads(details.read_text())


def kappa(pairs: list[tuple[bool, bool]]) -> float:
    n = len(pairs)
    if not n:
        return float("nan")
    po = sum(a == b for a, b in pairs) / n
    pa, pb = sum(a for a, _ in pairs) / n, sum(b for _, b in pairs) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job", type=Path)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--tasks", type=Path, default=ROOT / "datasets" / "scenario")
    ap.add_argument("-n", "--concurrency", type=int, default=6)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--env-file", type=Path, default=ROOT / ".env")
    args = ap.parse_args()
    load_env(args.env_file)

    cases = []
    for trial in sorted(args.job.glob("*__final")):
        out = trial / "artifacts" / "app" / "output" / "scenario.json"
        task = args.tasks / trial.name.split("__")[0]
        if out.is_file() and task.is_dir():
            cases.append((task, out))
    print(f"{len(cases)} cases x {len(args.models)} judges", flush=True)

    results: dict[str, dict[str, dict]] = {m: {} for m in args.models}
    jobs = [(m, task, out) for m in args.models for task, out in cases]
    with cf.ThreadPoolExecutor(args.concurrency) as pool:
        futs = {pool.submit(grade, task, out, m,
                            args.job / ".judges" / m.replace("/", "_") / task.name): (m, task.name)
                for m, task, out in jobs}
        for i, f in enumerate(cf.as_completed(futs), 1):
            m, case = futs[f]
            results[m][case] = f.result()
            if i % 20 == 0 or i == len(futs):
                print(f"  graded {i}/{len(futs)}", flush=True)

    # One row per (case, variant) item that has a scenario and was judged by every model.
    items: dict[tuple[str, str], dict[str, dict]] = {}
    errors = {m: 0 for m in args.models}
    for m, per_case in results.items():
        for case, d in per_case.items():
            for variant, res in (d.get("items") or {}).items():
                if "skip_reason" in res or not res.get("checks", {}).get("present"):
                    continue
                j = res.get("judge") or {}
                if "scores" not in j:
                    errors[m] += 1
                    continue
                items.setdefault((case, variant), {})[m] = res
    full = {k: v for k, v in items.items() if len(v) == len(args.models)}

    lines = [f"# Judge comparison: {args.job.name}", "",
             f"{len(cases)} cases; {len(full)} items graded by all of: {', '.join(args.models)}",
             "Judge errors (item not graded): " + ", ".join(f"{m} {n}" for m, n in errors.items()), ""]
    lines += ["## Per judge", "", "| judge | items passed | mean item score |", "|---|---|---|"]
    for m in args.models:
        rs = [v[m] for v in full.values()]
        lines.append(f"| {m} | {sum(r['passed'] for r in rs)}/{len(rs)} | "
                     f"{sum(r['score'] for r in rs) / max(len(rs), 1):.3f} |")
    lines.append("")

    for a, b in itertools.combinations(args.models, 2):
        pp = [(v[a]["passed"], v[b]["passed"]) for v in full.values()]
        agree = sum(x == y for x, y in pp)
        lines += [f"## {a} vs {b}", "",
                  f"Pass/fail agreement: {agree}/{len(pp)} ({agree / max(len(pp), 1):.0%}), "
                  f"Cohen's kappa {kappa(pp):.2f}",
                  f"- passed by both: {sum(x and y for x, y in pp)}; only {a}: "
                  f"{sum(x and not y for x, y in pp)}; only {b}: {sum(y and not x for x, y in pp)}; "
                  f"neither: {sum(not x and not y for x, y in pp)}", "",
                  f"| criterion | mean {a} | mean {b} | exact agreement | mean abs diff |",
                  "|---|---|---|---|---|"]
        for c in CRITERIA:
            sc = [(v[a]["rubric"][c], v[b]["rubric"][c]) for v in full.values()
                  if c in (v[a].get("rubric") or {}) and c in (v[b].get("rubric") or {})]
            if not sc:
                continue
            n = len(sc)
            lines.append(f"| {c} | {sum(x for x, _ in sc) / n:.2f} | {sum(y for _, y in sc) / n:.2f} | "
                         f"{sum(x == y for x, y in sc) / n:.0%} | "
                         f"{sum(abs(x - y) for x, y in sc) / n:.2f} |")
        lines += ["", f"### Items where {a} and {b} disagree on pass/fail", ""]
        for (case, variant), v in sorted(full.items()):
            if v[a]["passed"] == v[b]["passed"]:
                continue
            lines.append(f"**{case} {variant}** — {a}: {'pass' if v[a]['passed'] else 'fail'}, "
                         f"{b}: {'pass' if v[b]['passed'] else 'fail'}")
            for m in (a, b):
                low = [(c, s) for c, s in v[m]["judge"]["scores"].items() if s["score"] < 2]
                for c, s in sorted(low, key=lambda x: x[1]["score"])[:2]:
                    lines.append(f"- {m} {c}={s['score']}: {s['reason'][:300]}")
            lines.append("")

    report = "\n".join(lines) + "\n"
    out = args.report or args.job / "judge-comparison.md"
    out.write_text(report)
    print(report[:4000])
    print(f"full report: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
