"""Why do counterfactual items score higher? Per-task correctness pooled over runs."""
import collections, glob, json, os, sys
meta = json.load(open(sys.argv[1]))
src = sys.argv[2]  # 'agents' (run in ABCI project dir) or 'rag' (local repo)
acc = collections.defaultdict(list)   # (arm, task) -> [correct]
if src == "agents":
    for job in glob.glob("jobs/final-*-[qrs]"):
        arm = job.split("final-")[1].rsplit("-", 1)[0]
        for t in glob.glob(job + "/*__*/"):
            tid = os.path.basename(t.rstrip("/")).split("__")[0]
            a = t + "artifacts/app/output/answer.json"
            try: v = json.load(open(a)).get("verdict")
            except Exception: v = None
            acc[(arm, tid)].append(v == meta[tid]["verdict"])
else:
    for f in glob.glob("jobs/rag-final-*-k8-*-[qs][1-4]/results.json"):
        arm = os.path.basename(os.path.dirname(f))[10:].rsplit("-", 1)[0]
        for r in json.load(open(f)):
            acc[(arm, r["task"])].append(r["predicted"] == r["expected"])
arms = sorted({a for a, _ in acc})
def m(arm, tids):
    v = [x for t in tids for x in acc.get((arm, t), [])]
    return sum(v) / len(v) if v else float("nan")
kinds = collections.defaultdict(list)
for t, d in meta.items(): kinds[d["kind"]].append(t)
cfx = kinds["cfx"]
base = ["case-" + meta[t]["case"].lower() for t in cfx]
print("accuracy (pooled over runs); columns: case | struct | cfx | cfxstruct || case on the 20 cfx source cases | 30 other cases")
for a in arms:
    src20 = [b for b in base if b in meta]
    other = [t for t in kinds["case"] if t not in src20]
    print(f"{a:34}", " ".join(f"{m(a, kinds[k]):.2f}" for k in ("case", "struct", "cfx", "cfxstruct")), "||", f"{m(a, src20):.2f} {m(a, other):.2f}")
print("\nby verdict class (all arms pooled):")
for k in ("case", "struct", "cfx", "cfxstruct"):
    for c in ("possible_violation", "proceed"):
        ts = [t for t in kinds[k] if meta[t]["verdict"] == c]
        v = [x for a in arms for t in ts for x in acc.get((a, t), [])]
        print(f"  {k:10} {c:19} n={len(ts):2} acc {sum(v)/len(v):.2f}")
print("\ncfx by label_changed / edited field (all arms pooled, cfx+cfxstruct):")
g = collections.defaultdict(list)
for t in kinds["cfx"] + kinds["cfxstruct"]:
    v = [x for a in arms for x in acc.get((a, t), [])]
    g[("flip" if meta[t].get("label_changed") else "same", meta[t]["verdict"])] += v
    g[("field", meta[t].get("field"))] += v
for k, v in sorted(g.items(), key=str): print(f"  {k}: n_trials={len(v)} acc {sum(v)/len(v):.2f}")
