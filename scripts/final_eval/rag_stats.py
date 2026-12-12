import glob, json, statistics as st, sys
CLS = ("possible_violation", "proceed")
def kind(t):
    return t.split("-ps")[0]
def f1(rows, c):
    tp = sum(r["predicted"] == c and r["expected"] == c for r in rows)
    fp = sum(r["predicted"] == c and r["expected"] != c for r in rows)
    fn = sum(r["predicted"] != c and r["expected"] == c for r in rows)
    return 2*tp/(2*tp+fp+fn) if tp+fp+fn else float("nan")
def m(rows):
    v, p = f1(rows, CLS[0]), f1(rows, CLS[1])
    return {"macro": (v+p)/2, "f1v": v, "f1p": p, "reward": sum(r["passed"] for r in rows)/len(rows),
            "noans": sum(r["predicted"] not in CLS for r in rows)/len(rows)}
out = {}
for model, tag in (("qwen3.5-4b", "q"), ("qwen3.5-9b", "q"), ("dsv41flash", "s")):
    for ret in ("none", "bm25", "oracle-chunk", "oracle"):
        runs = []
        for f in sorted(glob.glob(f"jobs/rag-final-{ret}-k8-{model}-{tag}[1-4]/results.json")):
            rows = json.load(open(f))
            if len(rows) == 140: runs.append(rows)
        if not runs: continue
        ms = [m(r) for r in runs]
        s = lambda v: (st.mean(v), st.stdev(v) if len(v) > 1 else 0.0)
        o = {"runs": len(runs), **{k: s([x[k] for x in ms]) for k in ms[0]},
             "kinds": {k: s([m([r for r in run if kind(r["task"]) == k])["macro"] for run in runs]) for k in ("case","struct","cfx","cfxstruct")}}
        out[f"{ret} {model}"] = o
        print(f"{ret:13} {model:11} runs={o['runs']} macroF1 {o['macro'][0]:.3f}±{o['macro'][1]:.3f} | viol {o['f1v'][0]:.2f} proc {o['f1p'][0]:.2f} | reward {o['reward'][0]:.0%} | noans {o['noans'][0]:.0%}")
json.dump(out, open(sys.argv[1], "w"), indent=1)
