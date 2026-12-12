"""Progress and scores of the final-set Harbor jobs.
usage: python3 final_status.py [--full] jobs/final-*   (reads final-meta.json next to this file)
Counts every trial (attempts are separate trials). --full splits by task kind and verdict."""
import collections, json, os, sys
from pathlib import Path

meta = json.load(open(Path(__file__).with_name("final-meta.json")))
full = "--full" in sys.argv
for job in [Path(a) for a in sys.argv[1:] if a != "--full"]:
    if not job.is_dir():
        continue
    rows, errs = [], collections.Counter()
    for t in job.iterdir():
        if "__" not in t.name or not (t / "result.json").exists():
            continue
        tid = t.name.split("__")[0]
        r = json.load(open(t / "result.json"))
        e = r.get("exception_info")
        if e:
            errs[e["exception_type"]] += 1
        a = t / "artifacts/app/output/answer.json"
        try:
            v = json.load(open(a)).get("verdict") if a.exists() else None
        except Exception:
            v = "bad_json"
        rw = t / "verifier/reward.txt"
        reward = float(rw.read_text().strip() or 0) if rw.exists() else None
        rows.append((tid, v, reward))

    def f1(rs, cls):
        # A missing/invalid answer is never a prediction of cls, so it lowers recall only.
        tp = sum(r[1] == cls and meta[r[0]]["verdict"] == cls for r in rs)
        fp = sum(r[1] == cls and meta[r[0]]["verdict"] != cls for r in rs)
        fn = sum(r[1] != cls and meta[r[0]]["verdict"] == cls for r in rs)
        return 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else float("nan")

    def cell(rs):
        n = len(rs)
        fv, fp_ = f1(rs, "possible_violation"), f1(rs, "proceed")
        right = sum(r[2] == 1 for r in rs)
        none = sum(r[1] not in ("possible_violation", "proceed") for r in rs)
        return (f"macro-F1 {(fv + fp_) / 2:.2f} (violation {fv:.2f}, proceed {fp_:.2f}); "
                f"n={n}, reward {right / max(n, 1):.0%}, no answer {none / max(n, 1):.0%}")

    print(f"== {job.name}: {len(rows)} trials; {cell(rows)}; errors {dict(errs)}")
    if full:
        for key in ("kind",):
            g = collections.defaultdict(list)
            for r in rows:
                g[meta[r[0]][key]].append(r)
            for k in sorted(g):
                print(f"   {key}={k}: {cell(g[k])}")
