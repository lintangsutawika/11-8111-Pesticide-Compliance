"""Make counterfactual benchmark items from the case extractions.

Base: data/extractions_opus.jsonl (never changed). Annotations are not used.

For each case that can become a scenario (build_tasks.scenario_target, "applied"):
  1. copy its extraction
  2. change ONE fact field (the "counterfactual extraction")
  3. write a scenario from the edited facts, following instructions/SCENARIO_GUIDELINES.md
  4. decide the verdict by reading the full label PDFs (write_scenarios label tools)

Output: one file per counterfactual, <out-dir>/<case id>-cfNN.json
    cf_id            e.g. PS22-0139-cf01
    source_file      data/extractions_opus.jsonl
    case_id          the case the extraction belongs to
    original         {"verdict": ..., "extraction": {fact fields and their passages}}  (unchanged)
    counterfactual   {"id", "extraction": {fact fields, one edited}, "scenario", "verdict", "evidence"}
    diff             {"field", "before", "after"}  (computed by this script)
    why              what this counterfactual tests
    label_changed    true if the new verdict differs from the original verdict
    label_reason     why the verdict did or did not change
    checks           automatic checks;  checks_passed = every check passed
    judge            (after --judge) rubric scores 0-2;  judge_passed = no score of 0
    review           {"status": "pending", ...}

Original verdict: application_violation "yes" -> possible_violation; a no_violation case with
application details -> proceed (the same rule as build_tasks.scenario_target).

Labels: the label PDFs in pesticide-labels/ for the case's EPA numbers. If the case has a
pair file in scenarios/, the label files its evidence cites are downloaded from EPA PPLS
when missing. A case with no label on disk is skipped.

Usage:
  python3 scripts/make_counterfactuals_from_extractions.py [--limit N] [--ids PS22-0139 ...]
         [--per-case 2] [--parallel 20] [--out-dir counterfactuals_from_extractions]
         [--skip-existing] [--recheck] [--judge] [--redo-failed] [--dry-run]

Needs pdftotext and .env (LLM_BASE_URL, LLM_API_KEY, LLM_MODEL), as write_scenarios.py.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf_pool
import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from write_scenarios import Labels, agent_loop, chat, load_env  # noqa: E402
import build_tasks as bt  # noqa: E402

EXTRACTIONS = ROOT / "data" / "extractions_opus.jsonl"
POSSIBLE_VIOLATION = "possible_violation"
PROCEED = "proceed"
PPLS = "https://www3.epa.gov/pesticides/chem_search/ppls/"
DOWNLOAD_PAUSE = 2.0

# Fact fields of the extraction (EXTRACTION_GUIDELINES.md) that a counterfactual may change.
EDITABLE_FIELDS = ["weather", "nearby_sites", "buffer", "application_rate", "application_site",
                   "application_method", "equipment", "application_time", "application_date",
                   "target", "product_name", "applicator"]
# Fact fields shown to the writer (the edited one included).
FACT_FIELDS = ["pesticide_type", "product_name", "epa_id", "applicator", "target",
               "application_site", "location", "application_method", "equipment",
               "application_rate", "application_date", "application_time", "weather",
               "nearby_sites", "buffer"]

MIN_WORDS = 70
MAX_WORDS = 200

SYSTEM = """You make counterfactual benchmark items for a pesticide label compliance benchmark.
You cannot run commands. Read the pesticide labels with the tools list_labels, search_label
and read_label, and quote label text exactly as the tools show it. When you are done, call
submit with the output JSON object."""

INSTRUCTION = """## The team's rules (instructions/SCENARIO_GUIDELINES.md and SCENARIO_RUBRIC.md)

{guidelines}

{rubric}

## How these rules apply here

There is no case record in this task: the EXTRACTION below is the fact source (it takes the
place of "the record" in the rules). You do not write a case item and a twin. You write
counterfactual items: each one is the case's facts with ONE extraction field changed, written
as a scenario under the rules above (fact set, exact facts, generalised details, style,
evidence).

## The case's extraction (facts and the passages they came from)

Original verdict of these facts: {orig_verdict}

{facts}

## Labels you can read

{label_list}

## Task

Write {n} counterfactual items. For each one:

1. Choose ONE field to change from: {editable}. Give its new value in the same style as the
   extraction. For "weather", change only one part (wind speed OR wind direction OR
   temperature OR rain). The new value is the old value copied word for word with only that
   part changed: do not drop or rewrite the other readings or reports in the field. All
   other fields stay exactly as in the extraction.
2. Write the scenario from the edited facts, following the rules above: first person, a
   planned application, the whole fact set as far as the facts give it, 70-200 words, one
   paragraph, no names, places, case numbers, exact dates, hints or outcome words, and only
   these EPA Reg. Nos.: {epa_ids}. If a compass direction is needed and not given, you may
   construct it (rules section 4). List every constructed fact in "constructed" (rules
   section 4), including which report you used when the facts give conflicting readings.
3. Decide the verdict from the FULL label text (search the labels): "possible_violation" if
   a stated fact goes against a binding label requirement ("do not", "must", "only when", a
   stated maximum), "proceed" if no stated fact does (check every stated fact against every
   product's label). The verdict must not depend on a fact the scenario does not state.
   For "proceed", search EVERY product's label for each stated fact (wind speed and
   direction, rate, site, timing, nearby sites, buffers), and in label_reason name each
   product and say why its label allows the plan.
4. Evidence: complete label sentences, bullets or table rows, copied exactly as the tools
   show them, from the section for the scenario's method. Never a fragment. A sentence
   often runs over several lines of the label: copy the whole sentence as ONE quote, from
   its first word to its final period, with the lines joined by a space. Do not split one
   sentence into several quotes, and do not start or stop a quote at a line break. Each
   explanation may rely only on its own quote, not on label text you did not quote.
5. Make at least one counterfactual whose verdict differs from the original verdict
   ({orig_verdict}) and, if possible, one that keeps it.

Call submit with:
{{"counterfactuals": [
  {{"field": "<the field you changed>",
    "new_value": "<its new value>",
    "why": "<what this counterfactual tests>",
    "constructed": ["<each constructed fact and why; empty list if none>"],
    "scenario": "<the scenario>",
    "verdict": "possible_violation or proceed",
    "label_reason": "<why the verdict is the same as or different from the original verdict>",
    "evidence": [{{"label_file": "<label file name>", "quote": "<exact label text>",
                  "explanation": "<how the quote applies to the scenario>"}}]}}
]}}
"""

JUDGE_SYSTEM = """You review counterfactual benchmark items for a pesticide label compliance
benchmark, using the team's scenario rubric. Answer with JSON only."""

JUDGE_INSTRUCTION = """## The team's rules

{guidelines}

{rubric}

## What you are reviewing

A counterfactual item was written from a case EXTRACTION with ONE field changed. The edited
extraction takes the place of "the record" in the rubric.

Original extraction (verdict: {orig_verdict}):
{orig_facts}

Changed field: {field}
  before: {before}
  after:  {after}

Counterfactual scenario (verdict: {cf_verdict}):
{scenario}

Reason given for the verdict: {label_reason}

Label text cited:
{quotes}

## Score

Score each criterion 0, 1 or 2 as the rubric defines it:
- faithful: every fact in the scenario is in the edited extraction (or is a declared
  constructed direction); nothing contradicts it; the changed field appears as "after".
- complete: as the rubric defines it.
- neutral: as the rubric defines it.
- derivable: the cited label text and the stated facts settle the verdict; no unstated
  assumption is needed; the other verdict is not reasonably defensible.
- evidence: quotes are complete sentences/bullets that keep their conditions, from the right
  product's label and method, and are applied correctly.
- anonymous: as the rubric defines it.

Return JSON:
{{"scores": {{"faithful": {{"score": 0, "reason": "..."}}, "complete": {{...}}, "neutral": {{...}},
             "derivable": {{...}}, "evidence": {{...}}, "anonymous": {{...}}}},
  "summary": "<one sentence>"}}
"""
JUDGE_CRITERIA = ["faithful", "complete", "neutral", "derivable", "evidence", "anonymous"]


# --------------------------------------------------------------------------- helpers
def read_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def team_rules(name: str) -> str:
    path = ROOT / "instructions" / name
    if not path.is_file():
        sys.exit(f"missing {path}")
    return path.read_text()


def original_verdict(ext: dict) -> str | None:
    """possible_violation / proceed by build_tasks.scenario_target, or None (not usable)."""
    return bt.scenario_target(ext, "applied")


def fact_fields(ext: dict) -> dict:
    """The fact fields and their passages, as in the extraction."""
    facts = {}
    for field in FACT_FIELDS:
        if field in ext:
            facts[field] = ext[field]
        if field + "-passage" in ext:
            facts[field + "-passage"] = ext[field + "-passage"]
    return facts


def format_facts(facts: dict) -> str:
    lines = []
    for field in FACT_FIELDS:
        if field in facts:
            lines.append(f"- {field}: {json.dumps(facts[field], ensure_ascii=False)}")
    return "\n".join(lines)


DROP_CHARS = ["­", "®", "™", "©", "•", "·", "▪", "●",
              "​", "﻿"]
SAME_CHARS = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-",
              "—": "-", "‐": "-", "‑": "-", " ": " "}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text))
    for ch in DROP_CHARS:
        text = text.replace(ch, "")
    for ch, plain in SAME_CHARS.items():
        text = text.replace(ch, plain)
    return re.sub(r"\s+", " ", text).strip().lower()


def words(text: str) -> list[str]:
    return re.findall(r"\S+", text)


def quote_is_complete(quote: str) -> bool:
    """A complete sentence, bullet or table row, not a fragment."""
    text = unicodedata.normalize("NFKC", quote).strip()
    text = re.sub(r"^([•▪●\-\*o x]\s+)+", "", text)
    if len(words(text)) < 4:
        return False
    if not re.match(r"[A-Z0-9\"'(“]", text):
        return False
    if not re.search(r"[.!?:;)\"”]$", text):
        return False
    if text.endswith("-") or text.lower().endswith(("e.g.", "i.e.", "(e.g.", "(i.e.")):
        return False
    return True


def epa_numbers(text: str) -> set[str]:
    found = set()
    for m in re.findall(r"\b\d{1,6}-\d{1,5}(?:-\d{1,6})?\b", text):
        parts = m.split("-")
        # A short pair like "80-81" (degrees) or "6-8" (mph) is a range, not an EPA Reg. No.
        if len(parts[0]) + len(parts[1]) < 5:
            continue
        found.add(m)
    return found


def parse_json(text: str) -> dict:
    text = text.strip()
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if match:
        text = match.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in the reply")
    return json.loads(text[start:end + 1])


# --------------------------------------------------------------------------- labels
class CaseLabels(Labels):
    """write_scenarios.Labels loaded from a chosen list of files, plus quote matching
    against both the -layout text and the plain text."""

    def __init__(self, files: list[Path]):
        self.text = {}
        self.files = {}
        self.plain = {}
        for f in files:
            self.files[f.name] = f
            r = subprocess.run(["pdftotext", "-layout", str(f), "-"],
                               capture_output=True, text=True, timeout=120)
            t = r.stdout if r.returncode == 0 else ""
            lines = []
            for ln in t.splitlines():
                lines.append(re.sub(r"[ \t]+", " ", ln).rstrip())
            self.text[f.name] = lines

    def full_text(self, name: str) -> str:
        if name not in self.plain:
            t = ""
            f = self.files.get(name)
            if f is not None:
                r = subprocess.run(["pdftotext", str(f), "-"],
                                   capture_output=True, text=True, timeout=120)
                if r.returncode == 0:
                    t = r.stdout
            self.plain[name] = t
        return normalize(" ".join(self.text.get(name, []))) + " ||| " + normalize(self.plain[name])


def download_label(name: str, labels_dir: Path) -> bool:
    labels_dir.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(PPLS + name, timeout=300) as r:
            data = r.read()
    except Exception as e:
        print(f"    download failed: {name} ({e})")
        return False
    finally:
        time.sleep(DOWNLOAD_PAUSE)
    if not data.startswith(b"%PDF"):
        print(f"    download failed: {name} (not a PDF)")
        return False
    (labels_dir / name).write_bytes(data)
    print(f"    downloaded {name}")
    return True


def case_label_files(case_id: str, ext: dict, labels_dir: Path, download: bool) -> list[Path]:
    """Labels for the case's EPA numbers. Cited label files of the case's pair file (if any)
    are downloaded first when missing."""
    pair_file = ROOT / "scenarios" / f"{case_id}.json"
    if pair_file.is_file() and download:
        doc = json.loads(pair_file.read_text())
        for item in doc.get("items") or []:
            for ev in item.get("evidence") or []:
                name = ev.get("label_file", "")
                if name and not (labels_dir / name).is_file():
                    download_label(name, labels_dir)
    keys = set()
    for number in ext.get("epa_id") or []:
        key = bt.epa_key(number)
        if key:
            keys.add(key)
    found = []
    if labels_dir.is_dir():
        for path in sorted(labels_dir.iterdir()):
            if path.is_file() and path.name[:12] in keys:
                found.append(path)
    return found


def missing_labels(ext: dict, labels_dir: Path) -> list[str]:
    """The case's EPA Reg. Nos. that have no label PDF in labels_dir."""
    have = set()
    if labels_dir.is_dir():
        for path in labels_dir.iterdir():
            have.add(path.name[:12])
    missing = []
    for number in ext.get("epa_id") or []:
        key = bt.epa_key(number)
        if key and key not in have:
            missing.append(number)
    return missing


# --------------------------------------------------------------------------- checks
def run_checks(ext: dict, cf: dict, labels: CaseLabels, case_id: str, names: list[str]) -> dict:
    checks = {}
    field = str(cf.get("field", ""))
    scenario = str(cf.get("scenario", ""))
    checks["field_editable"] = field in EDITABLE_FIELDS
    checks["value_changed"] = normalize(cf.get("new_value", "")) != normalize(ext.get(field, ""))
    checks["verdict_valid"] = cf.get("verdict") in [POSSIBLE_VIOLATION, PROCEED]
    n_words = len(words(scenario))
    checks["length_70_200"] = MIN_WORDS <= n_words <= MAX_WORDS

    evidence = cf.get("evidence") or []
    in_labels = len(evidence) > 0
    complete = len(evidence) > 0
    for ev in evidence:
        quote = normalize(ev.get("quote", ""))
        text = labels.full_text(os.path.basename(str(ev.get("label_file", ""))))
        if not quote or quote not in text:
            in_labels = False
        if not quote_is_complete(str(ev.get("quote", ""))):
            complete = False
    checks["quotes_in_labels"] = in_labels
    checks["quotes_complete"] = complete

    allowed = set()
    for number in ext.get("epa_id") or []:
        allowed.add(bt.epa_key(number))
    unknown = []
    for number in epa_numbers(scenario):
        if bt.epa_key(number) not in allowed:
            unknown.append(number)
    checks["only_case_epa_numbers"] = len(unknown) == 0
    checks["no_case_number"] = case_id.lower() not in scenario.lower()
    names_ok = True
    for name in names:
        # Case-sensitive: names are capitalized, so "field" does not match a name "Field".
        if re.search(r"\b" + re.escape(name) + r"\b", scenario):
            names_ok = False
    checks["no_names_or_places"] = names_ok
    # Every product's label must have been readable, or a verdict cannot cover every product.
    checks["all_labels_on_disk"] = len(missing_labels(ext, ROOT / "pesticide-labels")) == 0
    return checks


def make_record(case_id: str, ext: dict, orig_verdict: str, cf: dict, number: int,
                labels: CaseLabels, names: list[str]) -> dict:
    cf_id = f"{case_id}-cf{number:02d}"
    field = str(cf.get("field", ""))
    original_facts = fact_fields(ext)
    edited = json.loads(json.dumps(original_facts))
    if field in edited or field in EDITABLE_FIELDS:
        edited[field] = cf.get("new_value", "")
        edited[field + "-passage"] = "(counterfactual: changed from the extraction)"
    checks = run_checks(ext, cf, labels, case_id, names)
    passed = True
    for ok in checks.values():
        if not ok:
            passed = False
    return {
        "cf_id": cf_id,
        "source_file": "data/extractions_opus.jsonl",
        "case_id": case_id,
        "original": {"verdict": orig_verdict, "extraction": original_facts},
        "counterfactual": {"id": cf_id, "extraction": edited, "scenario": cf.get("scenario", ""),
                           "verdict": cf.get("verdict", ""), "evidence": cf.get("evidence", []),
                           "constructed": cf.get("constructed", [])},
        "diff": {"field": field, "before": ext.get(field, "not_mentioned"),
                 "after": cf.get("new_value", "")},
        "why": cf.get("why", ""),
        "label_changed": cf.get("verdict") != orig_verdict,
        "label_reason": cf.get("label_reason", ""),
        "checks": checks,
        "checks_passed": passed,
        "review": {"status": "pending", "reviewer": "", "notes": ""},
    }


def can_write(path: Path) -> bool:
    if not path.exists():
        return True
    try:
        status = json.loads(path.read_text()).get("review", {}).get("status", "pending")
    except Exception:
        return False
    return status == "pending"


def case_files(out_dir: Path, case_id: str) -> list[Path]:
    return sorted(out_dir.glob(f"{case_id}-cf*.json"))


# --------------------------------------------------------------------------- cases
def load_cases(args) -> list[tuple[str, dict, str]]:
    cases = []
    for ext in read_jsonl(EXTRACTIONS):
        case_id = str(ext.get("case_id", ""))
        verdict = original_verdict(ext)
        if verdict is None:
            continue
        if args.ids:
            wanted = set()
            for i in args.ids:
                wanted.add(i.upper())
            if case_id.upper() not in wanted:
                continue
        if args.with_pair_only and not (ROOT / "scenarios" / f"{case_id}.json").is_file():
            continue
        cases.append((case_id, ext, verdict))
    cases.sort(key=lambda c: c[0])
    return cases


def case_names(case_id: str, ext: dict) -> list[str]:
    names = []
    record = ROOT / "data" / "cases" / f"{case_id}.txt"
    if record.is_file():
        names = bt.forbidden_names(record.read_text(errors="ignore"))
    for place in bt.forbidden_places(ext):
        names.append(place)
    return names


# --------------------------------------------------------------------------- judge
def judge_record(rec: dict, model: str) -> dict:
    quotes = []
    for ev in rec["counterfactual"].get("evidence") or []:
        quotes.append(f"- {ev.get('label_file')}: \"{ev.get('quote')}\"")
    prompt = JUDGE_INSTRUCTION.format(
        guidelines=team_rules("SCENARIO_GUIDELINES.md"), rubric=team_rules("SCENARIO_RUBRIC.md"),
        orig_verdict=rec["original"]["verdict"], orig_facts=format_facts(rec["original"]["extraction"]),
        field=rec["diff"]["field"], before=json.dumps(rec["diff"]["before"], ensure_ascii=False),
        after=json.dumps(rec["diff"]["after"], ensure_ascii=False),
        cf_verdict=rec["counterfactual"]["verdict"], scenario=rec["counterfactual"]["scenario"],
        label_reason=rec.get("label_reason", ""), quotes="\n".join(quotes) or "(none)")
    messages = [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": prompt}]
    reply = chat(model, messages, None)
    data = parse_json(reply["choices"][0]["message"].get("content") or "")
    scores = data.get("scores") or {}
    passed = True
    for c in JUDGE_CRITERIA:
        if int((scores.get(c) or {}).get("score", 0)) == 0:
            passed = False
    return {"model": model, "scores": scores, "summary": data.get("summary", ""), "passed": passed}


def run_judge(args, model: str) -> int:
    todo = []
    for path in sorted(args.out_dir.glob("*.json")):
        rec = json.loads(path.read_text())
        if (rec.get("review") or {}).get("status", "pending") != "pending":
            continue
        if "judge" in rec and not args.judge_again:
            continue
        todo.append(path)
    print(f"judging {len(todo)} files, {args.parallel} at a time, model {model}")
    lock = threading.Lock()
    result = {"pass": 0, "fail": [], "errors": 0}

    def one(path: Path) -> None:
        rec = json.loads(path.read_text())
        try:
            verdict = judge_record(rec, model)
        except Exception as e:
            with lock:
                result["errors"] = result["errors"] + 1
                print(f"  {rec['cf_id']}: judge error: {e}", flush=True)
            return
        rec["judge"] = verdict
        rec["judge_passed"] = verdict["passed"]
        with lock:
            path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
            if verdict["passed"]:
                result["pass"] = result["pass"] + 1
            else:
                low = []
                for c in JUDGE_CRITERIA:
                    if int((verdict["scores"].get(c) or {}).get("score", 0)) == 0:
                        low.append(c)
                result["fail"].append(f"{rec['cf_id']}: {', '.join(low)}")
            print(f"  {rec['cf_id']}: judge {'pass' if verdict['passed'] else 'FAIL'}", flush=True)

    with cf_pool.ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        futures = []
        for path in todo:
            futures.append(pool.submit(one, path))
        for f in futures:
            f.result()
    print(f"judge: {result['pass']} pass, {len(result['fail'])} fail, {result['errors']} errors")
    for line in result["fail"]:
        print("  " + line)
    return 0


def recheck(args) -> int:
    exts = {}
    for ext in read_jsonl(EXTRACTIONS):
        exts[ext["case_id"]] = ext
    labels_by_case = {}
    total = 0
    failing = []
    for path in sorted(args.out_dir.glob("*.json")):
        rec = json.loads(path.read_text())
        if (rec.get("review") or {}).get("status", "pending") != "pending":
            continue
        case_id = rec["case_id"]
        ext = exts[case_id]
        if case_id not in labels_by_case:
            labels_by_case[case_id] = CaseLabels(case_label_files(case_id, ext, args.labels_dir, False))
        cf = {"field": rec["diff"]["field"], "new_value": rec["diff"]["after"],
              "scenario": rec["counterfactual"]["scenario"], "verdict": rec["counterfactual"]["verdict"],
              "evidence": rec["counterfactual"]["evidence"]}
        checks = run_checks(ext, cf, labels_by_case[case_id], case_id, case_names(case_id, ext))
        passed = True
        bad = []
        for k, ok in checks.items():
            if not ok:
                passed = False
                bad.append(k)
        rec["checks"] = checks
        rec["checks_passed"] = passed
        path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
        total = total + 1
        if not passed:
            failing.append(f"{rec['cf_id']}: {', '.join(bad)}")
    print(f"rechecked {total} files: {total - len(failing)} pass, {len(failing)} fail")
    for line in failing:
        print("  " + line)
    return 0


def failed_cases(out_dir: Path) -> set[str]:
    found = set()
    for path in sorted(out_dir.glob("*.json")):
        rec = json.loads(path.read_text())
        if (rec.get("review") or {}).get("status", "pending") != "pending":
            continue
        if not rec.get("checks_passed", True) or rec.get("judge_passed") is False:
            found.add(rec["case_id"])
    return found


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", type=Path, default=ROOT / "counterfactuals_from_extractions")
    ap.add_argument("--labels-dir", type=Path, default=ROOT / "pesticide-labels")
    ap.add_argument("--ids", nargs="*", help="only these case ids")
    ap.add_argument("--limit", type=int, default=0, help="at most this many cases")
    ap.add_argument("--with-pair-only", action="store_true",
                    help="only cases that have a pair file in scenarios/ (their labels are known)")
    ap.add_argument("--per-case", type=int, default=2, help="counterfactuals per case")
    ap.add_argument("--parallel", type=int, default=1, help="cases run at the same time")
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("--model", help="default: LLM_MODEL without the litellm_proxy/ prefix")
    ap.add_argument("--skip-existing", action="store_true", help="skip cases that already have files")
    ap.add_argument("--redo-failed", action="store_true",
                    help="regenerate only cases whose files fail the checks or the judge")
    ap.add_argument("--recheck", action="store_true", help="re-run the checks only (no model calls)")
    ap.add_argument("--judge", action="store_true", help="score the files with the team's rubric")
    ap.add_argument("--judge-again", action="store_true", help="with --judge: re-score judged files")
    ap.add_argument("--no-download", action="store_true", help="do not download missing labels")
    ap.add_argument("--dry-run", action="store_true", help="print the first prompt and stop")
    ap.add_argument("--env-file", type=Path, default=ROOT / ".env")
    args = ap.parse_args()

    if args.recheck:
        return recheck(args)

    load_env(args.env_file)
    model = args.model or os.environ.get("LLM_MODEL", "").removeprefix("litellm_proxy/")
    if not args.dry_run and (not model or not os.environ.get("LLM_BASE_URL")):
        sys.exit("set LLM_MODEL and LLM_BASE_URL (and LLM_API_KEY) in .env or the environment")
    if args.judge:
        return run_judge(args, model)

    redo = set()
    if args.redo_failed:
        redo = failed_cases(args.out_dir)
        print(f"{len(redo)} cases to redo: {', '.join(sorted(redo)) or 'none'}")

    cases = load_cases(args)
    print(f"{len(cases)} cases from {EXTRACTIONS.name}")
    if not args.dry_run:
        args.out_dir.mkdir(parents=True, exist_ok=True)

    # Step 1, one case at a time: labels (downloads happen here) and prompts.
    jobs = []
    skipped = 0
    for case_id, ext, verdict in cases:
        # --limit counts cases that will actually run (after skipping cases with missing labels)
        if args.limit and len(jobs) >= args.limit:
            break
        if args.redo_failed and case_id not in redo:
            continue
        if args.skip_existing and not args.redo_failed and case_files(args.out_dir, case_id):
            continue
        files = case_label_files(case_id, ext, args.labels_dir, not args.no_download)
        missing = missing_labels(ext, args.labels_dir)
        if not files or missing or not ext.get("epa_id"):
            skipped = skipped + 1
            print(f"  {case_id}: skipped, no label on disk for {missing or ext.get('epa_id') or 'any product'}")
            continue
        labels = CaseLabels(files)
        epa_ids = ", ".join(ext.get("epa_id") or []) or "(none)"
        prompt = INSTRUCTION.format(
            guidelines=team_rules("SCENARIO_GUIDELINES.md"), rubric=team_rules("SCENARIO_RUBRIC.md"),
            orig_verdict=verdict, facts=format_facts(fact_fields(ext)), label_list=labels.list(),
            n=args.per_case, editable=", ".join(EDITABLE_FIELDS), epa_ids=epa_ids)
        if args.dry_run:
            if len(jobs) == 0:
                print("=" * 70)
                print(SYSTEM)
                print("-" * 70)
                print(prompt)
                print("=" * 70)
        jobs.append({"case_id": case_id, "ext": ext, "verdict": verdict, "labels": labels,
                     "prompt": prompt, "names": case_names(case_id, ext)})

    if args.dry_run:
        print(f"dry run: {len(jobs)} cases would run ({skipped} skipped for missing labels), "
              f"{len(jobs) * args.per_case} files at --per-case {args.per_case}. No model calls made.")
        return 0

    if args.redo_failed:
        removed = 0
        for job in jobs:
            for path in case_files(args.out_dir, job["case_id"]):
                if can_write(path):
                    path.unlink()
                    removed = removed + 1
        print(f"removed {removed} old pending files of those cases")

    print(f"{len(jobs)} cases to run, {args.parallel} at a time ({skipped} skipped for missing labels)")
    counts = {"written": 0, "failed": 0, "errors": 0}
    lock = threading.Lock()

    def run_job(job: dict) -> None:
        messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": job["prompt"]}]
        try:
            output = agent_loop(model, messages, job["labels"], args.max_steps, {})
        except Exception as e:
            with lock:
                counts["errors"] = counts["errors"] + 1
                print(f"  {job['case_id']}: model error: {e}", flush=True)
            return
        number = 0
        for cf in output.get("counterfactuals") or []:
            number = number + 1
            rec = make_record(job["case_id"], job["ext"], job["verdict"], cf, number,
                              job["labels"], job["names"])
            out = args.out_dir / f"{rec['cf_id']}.json"
            with lock:
                if not can_write(out):
                    continue
                out.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
                counts["written"] = counts["written"] + 1
                flag = ""
                if not rec["checks_passed"]:
                    counts["failed"] = counts["failed"] + 1
                    flag = "  (failed checks)"
                print(f"  {rec['cf_id']}: {rec['diff']['field']}, "
                      f"label_changed={rec['label_changed']}{flag}", flush=True)

    with cf_pool.ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        futures = []
        for job in jobs:
            futures.append(pool.submit(run_job, job))
        for f in futures:
            f.result()
    print(f"wrote {counts['written']} files to {args.out_dir} "
          f"({counts['failed']} failed checks, {counts['errors']} model errors)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
