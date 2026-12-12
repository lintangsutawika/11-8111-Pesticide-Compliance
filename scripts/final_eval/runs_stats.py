"""Mean ± std over runs for each agent arm and DR-Tulu2 (run on ABCI in the project dir).

An agent job with -k 2 holds 2 trials per task; trials are split into run 1 / run 2 by
start time within each task, so jobs -q (attempts 1-2) and -r (3-4) give 4 runs.
Per run: macro-F1, F1 per class, reward, no-answer rate. Missing/invalid answers are never
a prediction of either class (strict JSON, option A).
"""
import collections, glob, json, os, statistics as st, subprocess, sys, tempfile

meta = json.load(open("final-meta.json"))
CLS = ("possible_violation", "proceed")


def f1(rows, c):
    tp = sum(p == c and e == c for _, p, e, _ in rows)
    fp = sum(p == c and e != c for _, p, e, _ in rows)
    fn = sum(p != c and e == c for _, p, e, _ in rows)
    return 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else float("nan")


def metrics(rows, kind=None):
    rs = [r for r in rows if kind is None or meta[r[0]]["kind"] == kind]
    fv, fp = f1(rs, CLS[0]), f1(rs, CLS[1])
    return {"macro": (fv + fp) / 2, "f1v": fv, "f1p": fp,
            "reward": sum(r[3] for r in rs) / len(rs),
            "noans": sum(r[1] not in CLS for r in rs) / len(rs), "n": len(rs)}


def agent_runs(job):
    by_task = collections.defaultdict(list)
    for t in glob.glob(job + "/*__*/"):
        if not os.path.exists(t + "result.json"):
            continue
        r = json.load(open(t + "result.json"))
        tid = os.path.basename(t.rstrip("/")).split("__")[0]
        a = t + "artifacts/app/output/answer.json"
        try:
            v = json.load(open(a)).get("verdict") if os.path.exists(a) else None
        except Exception:
            v = None
        rw = t + "verifier/reward.txt"
        reward = float(open(rw).read().strip() or 0) == 1 if os.path.exists(rw) else False
        by_task[tid].append((r.get("started_at") or "", (tid, v, meta[tid]["verdict"], reward)))
    runs = [[], []]
    for tid, trials in by_task.items():
        for i, (_, row) in enumerate(sorted(trials)[:2]):
            runs[i].append(row)
    return [r for r in runs if len(r) == 140]


def drtulu_run(run):
    o = tempfile.mkdtemp()
    subprocess.run([sys.executable, "scripts/drtulu2_eval.py", "score", "--tasks", "compliance-final",
                    "--run", run, "--out", o], capture_output=True)
    rows = json.load(open(o + "/rows.json"))
    return [(r["task"], r["predicted"], r["expected"], r["passed"]) for r in rows]


arms = {}
for model in ("qwen3.5-4b", "qwen3.5-9b", "dsv41flash"):
    for agent in ("pi", "openhands"):
        tags = ("q", "r") if model != "dsv41flash" else ("s", "r")
        runs = []
        for tag in tags:
            runs += agent_runs(f"jobs/final-{agent}-{model}-{tag}")
        if runs:
            arms[f"{agent} + {model}"] = runs
dt = [drtulu_run(r) for r in sorted(glob.glob("drtulu2/runs/final-drtulu2-4b-[ab][12]"))]
arms["DR-Tulu2 (own harness)"] = [r for r in dt if len(r) == 140]

out = {}
for name, runs in arms.items():
    ms = [metrics(r) for r in runs]
    kinds = {k: [metrics(r, k)["macro"] for r in runs] for k in ("case", "struct", "cfx", "cfxstruct")}
    s = lambda v: (st.mean(v), st.stdev(v) if len(v) > 1 else 0.0)
    out[name] = {"runs": len(runs), **{k: s([m[k] for m in ms]) for k in ("macro", "f1v", "f1p", "reward", "noans")},
                 "kinds": {k: s(v) for k, v in kinds.items()}}
    o = out[name]
    print(f"{name:26} runs={o['runs']} macroF1 {o['macro'][0]:.3f}±{o['macro'][1]:.3f} | viol {o['f1v'][0]:.2f} proc {o['f1p'][0]:.2f} | "
          f"reward {o['reward'][0]:.0%}±{o['reward'][1]*100:.1f} | noans {o['noans'][0]:.0%} | "
          + " ".join(f"{k} {v[0]:.2f}±{v[1]:.2f}" for k, v in o["kinds"].items()))
json.dump(out, open("runs_stats.json", "w"), indent=1)
