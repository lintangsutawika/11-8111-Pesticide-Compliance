"""Track how scenario quality and judge agreement change over repeated revision rounds.

For each case: the writer (scripts/write_scenarios.py's agent loop) writes a pair, then for
up to --rounds rounds it is revised with feedback from the --feedback-model judge. Every
round's output is graded --samples times by every judge in --models (the judge is
stochastic, so the repeats give a standard error). Feedback for the next round comes
from the first feedback-model sample that did not pass; the case stops early only when
every feedback-model sample passes (later rounds then carry that output forward).

Layout (all cached, so a rerun resumes):
  jobs/<job>/<case>/r<k>/scenario.json
  jobs/<job>/<case>/r<k>/<model>/s<i>/details.json
  jobs/<job>/<case>/transcript.json, state.json
  jobs/<job>/tracking.json, tracking.md

Usage:
  python scripts/track_revisions.py --job-name revision-tracking --ids ps24-0143 ... \
      [--rounds 10] [--samples 4] [--feedback-model gpt-5.5] \
      [--models azure_ai/DeepSeek-V4.1-Flash gpt-5.5] [-n 4]
  python scripts/track_revisions.py --job-name revision-tracking --report-only
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import itertools
import json
import math
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from write_scenarios import SYSTEM, Labels, agent_loop, feedback, load_env  # noqa: E402
from compare_judges import grade, kappa  # noqa: E402

CRITERIA = ["faithful", "complete", "neutral", "derivable", "evidence", "anonymous", "minimal_change"]


def mdir(m: str) -> str:
    return m.replace("/", "_")


def grade_round(task: Path, rdir: Path, models: list[str], samples: int, pool) -> dict:
    """{model: [details per sample]} for one round's output (graded in parallel)."""
    futs = {(m, i): pool.submit(grade, task, rdir / "scenario.json", m, rdir / mdir(m) / f"s{i}")
            for m in models for i in range(samples)}
    return {m: [futs[(m, i)].result() for i in range(samples)] for m in models}


def run_case(task: Path, job: Path, a, judge_pool) -> str:
    case = task.name
    cdir = job / case
    cdir.mkdir(parents=True, exist_ok=True)
    state_f = cdir / "state.json"
    state = json.loads(state_f.read_text()) if state_f.is_file() else {}
    if state.get("done"):
        return f"{case}: cached ({state.get('rounds')} rounds)"
    env = task / "environment" / "case"
    labels = Labels(task / "environment" / "pesticide-labels")
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"{(task / 'instruction.md').read_text()}\n\n## Case record\n<record>\n"
                                    f"{(env / 'record.txt').read_text(errors='ignore')}\n</record>\n\n"
                                    f"## Extraction\n<extraction>\n"
                                    f"{(env / 'extraction.json').read_text(errors='ignore')}\n</extraction>\n\n"
                                    f"## Labels\n{labels.list()}"},
    ]
    usage: dict = {}
    k, error = 0, ""
    try:
        for k in range(a.rounds):
            rdir = cdir / f"r{k}"
            rdir.mkdir(parents=True, exist_ok=True)
            output = agent_loop(a.writer_model, messages, labels, a.max_steps, usage)
            (rdir / "scenario.json").write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n")
            grades = grade_round(task, rdir, a.models, a.samples, judge_pool)
            fb_samples = grades[a.feedback_model]
            ok = [d for d in fb_samples if "error" not in d or d.get("items") or d.get("skip_reason")]
            if not ok:
                raise RuntimeError(f"every {a.feedback_model} grading failed: {fb_samples[0].get('error', '')[:300]}")
            fbs = [feedback(d) for d in ok]
            fb = next((f for f in fbs if f), None)
            print(f"  {case} r{k}: " + "  ".join(
                f"{m.split('/')[-1]} {sum(sum(bool(r.get('passed')) for r in (d.get('items') or {}).values()) for d in g)}"
                f"/{2 * len(g)}" for m, g in grades.items()), flush=True)
            if fb is None:
                break
            messages.append({"role": "user", "content": fb})
    except Exception as e:
        error = f"{type(e).__name__}: {e}\n{traceback.format_exc()[-1000:]}"
    (cdir / "transcript.json").write_text(json.dumps(messages, indent=1, ensure_ascii=False))
    state = {"done": not error, "rounds": k + 1, "error": error, "usage": usage}
    state_f.write_text(json.dumps(state, indent=2))
    return f"{case}: {k + 1} rounds" + (f"  ERROR {error[:200]}" if error else "")


# ---------------------------------------------------------------- report

def item_stats(d: dict) -> tuple[list[bool], list[float], dict[str, dict[str, int]]]:
    """Per case-slot (case, twin): passed, score, rubric. A skipped/missing item is not
    passed and scores 0 (a whole-case skip too)."""
    items = d.get("items") or {}
    passed, scores, rub = [], [], {}
    for v in ("case", "twin"):
        r = items.get(v) or {}
        passed.append(bool(r.get("passed")))
        scores.append(float(r.get("score", 0.0)) if "skip_reason" not in r else 0.0)
        if r.get("rubric"):
            rub[v] = r["rubric"]
    return passed, scores, rub


def mean_se(xs: list[float]) -> tuple[float, float]:
    n = len(xs)
    if not n:
        return float("nan"), float("nan")
    m = sum(xs) / n
    if n < 2:
        return m, float("nan")
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    return m, sd / math.sqrt(n)


def report(job: Path, models: list[str], rounds: int, samples: int, fb_model: str = "gpt-5.5") -> None:
    cases = sorted(p for p in job.iterdir() if p.is_dir() and (p / "r0").is_dir())

    def load(c: Path, k: int, m: str, i: int) -> dict | None:
        # carry the last graded round forward when a case stopped early
        last = max(int(p.name[1:]) for p in c.glob("r*") if (p / mdir(m) / f"s{i}" / "details.json").is_file()) \
            if any(c.glob(f"r*/{mdir(m)}/s{i}/details.json")) else None
        if last is None:
            return None
        kk = min(k, last)
        st = json.loads((c / "state.json").read_text()) if (c / "state.json").is_file() else {}
        if k > last and not st.get("done"):
            return None  # still running / errored: do not carry forward
        return json.loads((c / f"r{kk}" / mdir(m) / f"s{i}" / "details.json").read_text())

    table = {}
    for k in range(rounds):
        row = {}
        # cases with all samples of all models available at this round
        ready = [c for c in cases if all(load(c, k, m, i) is not None for m in models for i in range(samples))]
        if not ready:
            break
        per_sample = {m: [] for m in models}
        for m in models:
            for i in range(samples):
                ds = [load(c, k, m, i) for c in ready]
                st = [item_stats(d) for d in ds]
                passed = [p for s in st for p in s[0]]
                score = [x for s in st for x in s[1]]
                pairs = [all(s[0]) for s in st]
                crit = {c: [r[c] for s in st for r in s[2].values() if c in r] for c in CRITERIA}
                per_sample[m].append({"pass": sum(passed) / len(passed), "score": sum(score) / len(score),
                                      "pairs": sum(pairs) / len(pairs), "passed": passed,
                                      "crit": {c: sum(v) / len(v) for c, v in crit.items() if v}})
            row[m] = {key: mean_se([s[key] for s in per_sample[m]]) for key in ("pass", "score", "pairs")}
            row[m]["crit"] = {c: mean_se([s["crit"][c] for s in per_sample[m] if c in s["crit"]])
                              for c in CRITERIA}
        for a, b in itertools.combinations(models, 2):
            ks, ags = [], []
            for i, j in itertools.product(range(samples), range(samples)):
                pp = list(zip(per_sample[a][i]["passed"], per_sample[b][j]["passed"]))
                ks.append(kappa(pp))
                ags.append(sum(x == y for x, y in pp) / len(pp))
            row[f"{a} vs {b}"] = {"kappa": mean_se([x for x in ks if x == x]), "agree": mean_se(ags)}
        for m in models:  # self-consistency: agreement between a judge's own repeats
            ags = [sum(x == y for x, y in zip(per_sample[m][i]["passed"], per_sample[m][j]["passed"]))
                   / len(per_sample[m][i]["passed"]) for i, j in itertools.combinations(range(samples), 2)]
            row[m]["self_agree"] = mean_se(ags)
        row["n_cases"] = len(ready)
        # keep-best view: per case, the round <= k with the most feedback-model passes (earliest on ties)
        def npass(c, kk):
            return sum(sum(item_stats(load(c, kk, fb_model, i))[0]) for i in range(samples))
        best = {c: max(range(k + 1), key=lambda kk: (npass(c, kk), -kk)) for c in ready}
        for m in models:
            ps, prs = [], []
            for i in range(samples):
                st = [item_stats(load(c, best[c], m, i)) for c in ready]
                passed = [p for s_ in st for p in s_[0]]
                ps.append(sum(passed) / len(passed))
                prs.append(sum(all(s_[0]) for s_ in st) / len(st))
            row[m]["best_pass"], row[m]["best_pairs"] = mean_se(ps), mean_se(prs)
        table[k] = row

    f = lambda ms: f"{ms[0]:.2f} ± {ms[1]:.2f}" if ms[1] == ms[1] else f"{ms[0]:.2f}"
    lines = [f"# Revision tracking: {job.name}", "",
             f"{len(cases)} cases, up to {rounds} rounds, {samples} judge samples per round. "
             "Values are mean ± standard error over the judge samples. Items: 2 per case "
             "(skipped/missing count as failed). A case that stopped early carries its last output forward.", ""]
    for m in models:
        lines += [f"## {m}", "", "| round | cases | item pass rate | complete pairs | mean item score | self-agreement |",
                  "|---|---|---|---|---|---|"]
        for k, row in table.items():
            r = row[m]
            lines.append(f"| {k} | {row['n_cases']} | {f(r['pass'])} | {f(r['pairs'])} | {f(r['score'])} | "
                         f"{f(r['self_agree'])} |")
        lines += ["", "| round | " + " | ".join(CRITERIA) + " |", "|---" * (len(CRITERIA) + 1) + "|"]
        for k, row in table.items():
            lines.append(f"| {k} | " + " | ".join(f(row[m]['crit'][c]) for c in CRITERIA) + " |")
        lines.append("")
    lines += [f"## Keep the best round so far (by {fb_model} passes)", "",
              "| round | " + " | ".join(f"{m.split('/')[-1]} item pass | {m.split('/')[-1]} complete pairs"
                                       for m in models) + " |",
              "|---" * (2 * len(models) + 1) + "|"]
    for k, row in table.items():
        lines.append(f"| {k} | " + " | ".join(f"{f(row[m]['best_pass'])} | {f(row[m]['best_pairs'])}"
                                              for m in models) + " |")
    lines.append("")
    for a, b in itertools.combinations(models, 2):
        key = f"{a} vs {b}"
        lines += [f"## {key}", "", "| round | pass/fail agreement | Cohen's kappa |", "|---|---|---|"]
        for k, row in table.items():
            lines.append(f"| {k} | {f(row[key]['agree'])} | {f(row[key]['kappa'])} |")
        lines.append("")
    (job / "tracking.md").write_text("\n".join(lines) + "\n")
    (job / "tracking.json").write_text(json.dumps(table, indent=1))
    print("\n".join(lines))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", type=Path, default=ROOT / "datasets" / "scenario")
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--job-name", required=True)
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--samples", type=int, default=4)
    ap.add_argument("--models", nargs="+", default=["azure_ai/DeepSeek-V4.1-Flash", "gpt-5.5"])
    ap.add_argument("--feedback-model", default="gpt-5.5")
    ap.add_argument("--writer-model")
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("-n", "--concurrency", type=int, default=4, help="cases in parallel")
    ap.add_argument("--judge-concurrency", type=int, default=12)
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--env-file", type=Path, default=ROOT / ".env")
    a = ap.parse_args()
    load_env(a.env_file)
    a.writer_model = a.writer_model or os.environ.get("LLM_MODEL", "").removeprefix("litellm_proxy/")
    if a.feedback_model not in a.models:
        a.models.append(a.feedback_model)
    job = ROOT / "jobs" / a.job_name
    job.mkdir(parents=True, exist_ok=True)
    if not a.report_only:
        tasks = sorted(p for p in a.tasks.iterdir() if (p / "instruction.md").is_file())
        if a.ids:
            tasks = [t for t in tasks if t.name in set(a.ids)]
        print(f"{len(tasks)} cases, writer {a.writer_model}, feedback {a.feedback_model}, "
              f"judges {a.models} x{a.samples}", flush=True)
        with cf.ThreadPoolExecutor(a.judge_concurrency) as jp, cf.ThreadPoolExecutor(a.concurrency) as cp:
            futs = [cp.submit(run_case, t, job, a, jp) for t in tasks]
            for i, fu in enumerate(cf.as_completed(futs), 1):
                print(f"[{i}/{len(tasks)}] {fu.result()}", flush=True)
    report(job, a.models, a.rounds, a.samples, a.feedback_model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
