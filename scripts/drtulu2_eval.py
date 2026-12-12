"""Evaluate DR-Tulu2 on the compliance tasks with its own harness (search + webterminal).

DR-Tulu2 (allenai/DR-Tulu2-4B) runs in its own client (`python -m drtulu2.eval.generate`) with
its own BM25 search and webterminal services, so it reads the labels through `search(query)`
and `webterminal("browse <url> | rg ...")` instead of a sandbox. This script:

  prep   label texts -> their corpus JSONL ({id, url, title, contents}); compliance tasks ->
         their question JSONL ({id, question}). The question is our task instruction with the
         sandbox parts (label directory, answer.json) replaced by "answer with this JSON".
  score  their trajectories -> answer.json per task (the JSON in the final assistant message)
         -> our tests/verify.py -> macro-F1 / reward / no-answer by task kind.

Usage:
  python scripts/drtulu2_eval.py prep --tasks datasets/compliance-final \
      --texts jobs/.rag-index/text --out <dir>          # writes corpus.jsonl, questions.jsonl
  python scripts/drtulu2_eval.py score --tasks datasets/compliance-final --run <generate output dir> \
      [--out <dir>]
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import subprocess
import sys
from pathlib import Path

PPLS = "https://www3.epa.gov/pesticides/chem_search/ppls/"

QUESTION = """# Pesticide Label Compliance

You advise people on pesticide applications. The documents you can search are the official
U.S. EPA pesticide product labels for the pesticides relevant to this task, one document per
label; each document's URL ends in the label's file name, `<EPA registration number>-<date>.pdf`.
**The label is the law**: treat these documents as the only authoritative reference for what is
and is not permitted.

## Question

{scenario}

## Your task

Using the labels as your reference, decide whether the person can go ahead with the
application as they describe it.

- `possible_violation` — as described, at least one part of the application would go
  against a label requirement (e.g. a site or crop the label does not list, a rate or
  number of applications above the maximum, wind or weather conditions the label
  prohibits, a missing buffer, re-entry or pre-harvest interval, PPE, ...).
- `proceed` — everything described is allowed by the label(s).

## Output

Your final answer must be only this JSON object, with this exact shape:

{{"verdict": "possible_violation", "evidence": [{{"label_file": "001381-00102-20150622.pdf", "quote": "Do not apply more than 2 times per season.", "explanation": "The scenario describes a third application in the same season."}}]}}

Requirements:

- `verdict` must be exactly `"possible_violation"` or `"proceed"`.
- `evidence` must be a non-empty list. Each item must contain:
  - `label_file`: the file name at the end of the URL of the label the quote comes from.
  - `quote`: text copied **verbatim** from that label that supports your verdict.
  - `explanation`: how the quoted text applies to the scenario.
- For `proceed`, cite the label text that permits the described actions (e.g. the
  listed crop, the allowed rate)."""


def scenario_of(task: Path) -> str:
    text = (task / "instruction.md").read_text()
    m = re.search(r"## Question\s*\n(.*?)\n## Your task", text, re.S)
    if not m:
        sys.exit(f"{task}: no ## Question section")
    return m.group(1).strip()


def title_of(name: str, text: str) -> str:
    # The registration number is what scenarios cite; label first lines are mostly EPA
    # stamp boilerplate ("UNITED STATES ENVIRONMENTAL PROTECTION AGENCY"), so leave them out.
    reg = re.match(r"(\d+)-(\d+)-(\d{8})", name)
    if reg:
        return f"EPA Reg. No. {int(reg[1])}-{int(reg[2])} pesticide label ({reg[3][:4]}-{reg[3][4:6]}-{reg[3][6:]})"
    return name


def prep(args) -> int:
    tasks = sorted(p for p in args.tasks.iterdir() if (p / "instruction.md").is_file())
    labels = sorted(p.name for p in (tasks[0] / "environment" / "pesticide-labels").glob("*.pdf"))
    args.out.mkdir(parents=True, exist_ok=True)
    with open(args.out / "corpus.jsonl", "w") as f:
        for name in labels:
            txt = args.texts / (Path(name).stem + ".txt")
            if not txt.is_file():
                r = subprocess.run(["pdftotext", "-layout",
                                    str(tasks[0] / "environment" / "pesticide-labels" / name), "-"],
                                   capture_output=True, text=True, check=True)
                txt.write_text(r.stdout)
            contents = txt.read_text()
            f.write(json.dumps({"id": Path(name).stem, "url": PPLS + name,
                                "title": title_of(name, contents), "contents": contents}) + "\n")
    with open(args.out / "questions.jsonl", "w") as f:
        for t in tasks:
            f.write(json.dumps({"id": t.name, "question": QUESTION.format(scenario=scenario_of(t))}) + "\n")
    print(f"{len(labels)} documents -> {args.out}/corpus.jsonl; {len(tasks)} questions -> {args.out}/questions.jsonl")
    return 0


def final_message(payload: dict) -> str | None:
    """Content of the last sampled assistant message without tool calls (their grader's rule)."""
    for node in reversed(payload.get("nodes") or []):
        msg = node.get("message") or {}
        if msg.get("role") == "assistant" and node.get("sampled", True):
            if msg.get("tool_calls"):
                return None
            return msg.get("content") or ""
    return None


def parse_answer(text: str | None) -> dict | None:
    if not text:
        return None
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    dec, found = json.JSONDecoder(), None
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = dec.raw_decode(text, m.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "verdict" in obj:
            found = obj
    return found


def f1(rows: list[dict], cls: str) -> float:
    tp = sum(r["predicted"] == cls and r["expected"] == cls for r in rows)
    fp = sum(r["predicted"] == cls and r["expected"] != cls for r in rows)
    fn = sum(r["predicted"] != cls and r["expected"] == cls for r in rows)
    return 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else float("nan")


def score(args) -> int:
    out = args.out or (args.run / "scored")
    out.mkdir(parents=True, exist_ok=True)
    records = {}
    for kind in ("eval", "eval-failed"):
        for f in args.run.glob(f"artifacts/*/trajectories/{kind}/*.jsonl"):
            for line in f.read_text().splitlines():
                rec = json.loads(line)
                qid = str(rec.get("question_id"))
                if kind == "eval" or qid not in records:
                    records[qid] = (kind, rec.get("payload") or {})
    rows = []
    for task in sorted(p for p in args.tasks.iterdir() if (p / "instruction.md").is_file()):
        kind, payload = records.get(task.name, ("missing", {}))
        answer = parse_answer(final_message(payload)) if payload else None
        d = out / task.name
        d.mkdir(exist_ok=True)
        (d / "answer.json").write_text(json.dumps(answer, indent=2) if answer else "")
        t = task / "tests"
        subprocess.run([sys.executable, str(t / "verify.py"), "--expected", str(t / "expected.json"),
                        "--answer", str(d / "answer.json"),
                        "--labels-dir", str(task / "environment" / "pesticide-labels"),
                        "--details", str(d / "details.json")], capture_output=True, text=True)
        det = json.loads((d / "details.json").read_text()) if (d / "details.json").is_file() else {}
        rows.append({"task": task.name, "status": kind, "stop": payload.get("stop_condition"),
                     "expected": json.loads((t / "expected.json").read_text())["verdict"],
                     "predicted": (answer or {}).get("verdict"), "passed": bool(det.get("passed"))})
    lines = [f"# DR-Tulu2: {args.run.name}", "",
             "| subset | n | macro-F1 | F1 violation | F1 proceed | reward | no answer |",
             "|---|---|---|---|---|---|---|"]
    groups = {"all": rows}
    for r in rows:
        groups.setdefault(r["task"].split("-", 1)[0], []).append(r)
    for name, rs in groups.items():
        fv, fp = f1(rs, "possible_violation"), f1(rs, "proceed")
        none_ = sum(r["predicted"] not in ("possible_violation", "proceed") for r in rs)
        lines.append(f"| {name} | {len(rs)} | {(fv + fp) / 2:.2f} | {fv:.2f} | {fp:.2f} | "
                     f"{sum(r['passed'] for r in rs) / len(rs):.0%} | {none_ / len(rs):.0%} |")
    lines += ["", "Trajectory status: " + str(dict(collections.Counter(r["status"] for r in rows))),
              "Stop conditions: " + str(dict(collections.Counter(str(r["stop"]) for r in rows)))]
    (out / "rows.json").write_text(json.dumps(rows, indent=1))
    (out / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prep")
    p.add_argument("--tasks", type=Path, required=True)
    p.add_argument("--texts", type=Path, required=True, help="cache of pdftotext -layout outputs")
    p.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("score")
    s.add_argument("--tasks", type=Path, required=True)
    s.add_argument("--run", type=Path, required=True)
    s.add_argument("--out", type=Path)
    args = ap.parse_args()
    return prep(args) if args.cmd == "prep" else score(args)


if __name__ == "__main__":
    sys.exit(main())
