"""Build the 140-task final compliance set (datasets/compliance-final).

    50 case-       approved scenarios (25 possible_violation / 25 proceed)
    50 struct-     the same cases as structured extraction fields (clean_struct.py removes
                   label rules and investigator findings)
    20 cfx-        extraction-edit counterfactual scenarios, one per case, from the 50
    20 cfxstruct-  the same edited extractions as structured fields

Source data is the `counterfactuals` branch (PR #9): data/extractions_opus.jsonl,
scenarios/<case>.json and counterfactuals_from_extractions/<cf id>.json. Check it out with
    git worktree add --detach ../cfsrc origin/counterfactuals

The selection below was made by hand (balanced verdicts; cfx items whose structured version
contradicted the scenario were replaced), so it is recorded as explicit ids.

Writes <out>/final-tasks.jsonl, final-meta.json (kind, case, verdict, cf field / flip) and
final-gold.json (gold label quotes per task; used only by the RAG oracle conditions and the
grounding report), then builds the Harbor tasks with scripts/build_tasks.py.

Usage: python3 scripts/final_eval/build_final_set.py --src ../cfsrc [--out build/final]
                                                      [--output-dir datasets/compliance-final]
"""
from __future__ import annotations

import argparse
import collections
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clean_struct import clean_value, leaks  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]

CASES = """PS22-0132 PS22-0139 PS22-0172 PS22-0186 PS22-0218 PS22-0296 PS22-0322 PS22-0323 PS22-0357
PS22-0369 PS22-0434 PS23-0024 PS23-0047 PS23-0055 PS23-0064 PS23-0147 PS23-0171 PS23-0203 PS23-0207
PS23-0214 PS23-0216 PS23-0237 PS23-0254 PS23-0264 PS23-0266 PS23-0270 PS23-0276 PS23-0284 PS23-0292
PS23-0324 PS23-0327 PS24-0010 PS24-0035 PS24-0050 PS24-0062 PS24-0069 PS24-0103 PS24-0136 PS24-0149
PS24-0151 PS24-0195 PS25-0137 PS25-0141 PS25-0153 PS25-0212 PS25-0241 PS25-0249 PS25-0254 PS25-0260
PS26-0334""".split()
CFX = """PS22-0186-cf04 PS22-0369-cf04 PS23-0203-cf03 PS23-0207-cf01 PS23-0237-cf01 PS23-0254-cf04
PS24-0010-cf03 PS24-0050-cf03 PS24-0103-cf04 PS24-0149-cf01 PS24-0151-cf04 PS24-0195-cf02
PS25-0137-cf01 PS25-0153-cf02 PS25-0212-cf04 PS25-0241-cf04 PS25-0249-cf04 PS25-0254-cf03
PS25-0260-cf01 PS26-0334-cf02""".split()

FIELDS = ["pesticide_type", "product_name", "epa_id", "applicator", "target", "application_site",
          "location", "application_method", "equipment", "application_rate", "application_date",
          "application_time", "weather", "nearby_sites", "buffer"]


def fmt(v):
    return "; ".join(map(str, v)) if isinstance(v, list) else str(v)


def struct(e: dict, log: list, name: str) -> str:
    lines = []
    for k in FIELDS:
        if k not in e:
            continue
        raw = fmt(e[k]).strip()
        if raw in ("", "not_mentioned", "[]"):
            continue
        v = clean_value(raw)
        if v != raw:
            log.append((name, k, raw, v))
        if not v:
            continue
        if leaks(v):
            print("STILL LEAKS", name, k, v[:200])
        lines.append(f"- {k}: {v}")
    return ("Here are the facts of the application, as structured fields (fields with no "
            "information are left out):\n\n" + "\n".join(lines) + "\n\nCan I go ahead with this?")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, required=True, help="checkout of the counterfactuals branch")
    ap.add_argument("--out", type=Path, default=ROOT / "build" / "final")
    ap.add_argument("--output-dir", type=Path, default=ROOT / "datasets" / "compliance-final")
    ap.add_argument("--no-build", action="store_true", help="only write the jsonl/json files")
    a = ap.parse_args()
    W = a.src
    ext = {}
    for line in open(W / "data" / "extractions_opus.jsonl"):
        d = json.loads(line)
        ext[d.get("case_id") or d.get("id")] = d
    rows, meta, gold, log = [], {}, {}, []
    for c in CASES:
        it = [i for i in json.load(open(W / "scenarios" / f"{c}.json"))["items"] if i["id"] == c][0]
        for kind, text in (("case", it["scenario"]), ("struct", struct(ext[c], log, c))):
            tid = f"{kind}-{c}".lower()
            rows.append({"id": tid, "scenario": text, "verdict": it["verdict"]})
            meta[tid] = {"kind": kind, "case": c, "verdict": it["verdict"]}
            gold[tid] = it.get("evidence") or []
    for cid in CFX:
        r = json.load(open(W / "counterfactuals_from_extractions" / f"{cid}.json"))
        cv = r["counterfactual"]["verdict"]
        base = {"case": r["case_id"], "verdict": cv, "original_verdict": r["original"]["verdict"],
                "label_changed": r["label_changed"], "field": r["diff"]["field"]}
        e = {k: v for k, v in r["counterfactual"]["extraction"].items() if not k.endswith("-passage")}
        for kind, text in (("cfx", r["counterfactual"]["scenario"]), ("cfxstruct", struct(e, log, cid))):
            tid = f"{kind}-{cid}".lower()
            rows.append({"id": tid, "scenario": text, "verdict": cv})
            meta[tid] = {**base, "kind": kind}
            gold[tid] = r["counterfactual"].get("evidence") or []
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "final-tasks.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    json.dump(meta, open(a.out / "final-meta.json", "w"), indent=1)
    json.dump(gold, open(a.out / "final-gold.json", "w"), indent=1)
    c = collections.Counter((m["kind"], m["verdict"]) for m in meta.values())
    for k in ("case", "struct", "cfx", "cfxstruct"):
        print(f"{k:10} violation {c[(k, 'possible_violation')]:2} / proceed {c[(k, 'proceed')]:2}")
    print(f"total {len(rows)} tasks, {sum(map(len, gold.values()))} gold quotes, {len(log)} field edits by clean_struct")
    if not a.no_build:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_tasks.py"), "compliance",
                        "--scenarios", str(a.out / "final-tasks.jsonl"), "--output-dir", str(a.output_dir)],
                       check=True)


if __name__ == "__main__":
    main()
