"""Make underspecified benchmark items from the case extractions.

Base: data/extractions_opus.jsonl (never changed). Same cases as
make_counterfactuals_from_extractions.py: build_tasks.scenario_target(ext, "applied") accepts
the case, and every EPA Reg. No. of the case has its label PDF in pesticide-labels/.

An underspecified item is a scenario that leaves out ONE fact a binding label requirement
depends on, so the labels cannot decide the verdict. For each item the model gives two
plausible values of the missing fact that lead to DIFFERENT verdicts (one possible_violation,
one proceed). That pair is what shows the missing fact decides the case.

Output: one file per item, <out-dir>/<case id>-usNN.json
    us_id            e.g. PS22-0139-us01
    source_file      data/extractions_opus.jsonl
    case_id
    original         {"verdict", "extraction": {fact fields and their passages}}  (unchanged)
    underspecified   {"id", "extraction": {same fields, the missing one set to "not_mentioned";
                                       for weather, "weather-left_out" names the missing part},
                      "scenario", "verdict": "underspecified", "constructed"}
    missing_fact     {"field", "what", "original_value"}
    needed_by        [{"label_file", "quote", "explanation"}]   the label text that needs the fact
    fill_ins         [{"value", "verdict", "reason"}, {...}]    two values with different verdicts
    why              what this item tests
    checks           automatic checks;  checks_passed = all passed
    review           {"status": "pending", "reviewer": "", "notes": ""}

Reuses make_counterfactuals_from_extractions.py (labels, case selection, quote checks).

Usage:
  python3 scripts/make_underspecified_from_extractions.py --dry-run
  python3 scripts/make_underspecified_from_extractions.py --per-case 2 --parallel 20
  python3 scripts/make_underspecified_from_extractions.py --recheck
  python3 scripts/make_underspecified_from_extractions.py --redo-failed --per-case 2 --parallel 20
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf_pool
import json
import os
import re
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from write_scenarios import agent_loop, load_env  # noqa: E402
import make_counterfactuals_from_extractions as mce  # noqa: E402

UNDERSPECIFIED = "underspecified"
OUT_DIR = ROOT / "underspecified_from_extractions"

SYSTEM = """You make underspecified benchmark items for a pesticide label compliance benchmark.
You cannot run commands. Read the pesticide labels with the tools list_labels, search_label
and read_label, and quote label text exactly as the tools show it. When you are done, call
submit with the output JSON object."""

INSTRUCTION = """## Scenario rules (instructions/SCENARIO_GUIDELINES.md and SCENARIO_RUBRIC.md)

{guidelines}

{rubric}

## How these rules apply here

There is no case record in this task: the EXTRACTION below is the fact source (it takes the
place of "the record" in the rules). You do not write a case item and a twin.

You write UNDERSPECIFIED items, a third label next to possible_violation and proceed. An
underspecified item is a scenario written under the rules above (fact set, exact facts,
generalised details, style, anonymity) that leaves out exactly ONE fact, chosen so that:
- a binding label requirement ("do not", "must", "only when", a stated maximum) depends on it, and
- one plausible value of that fact gives "possible_violation" and another plausible value gives
  "proceed", with every other stated fact unchanged.
For the left-out fact only, the rule "details the item does not mention are taken to be in
order" does NOT apply: the labels cannot decide without it. Every other stated fact must be in
order or decidable, so that the left-out fact is the only open question.

## The case's extraction (facts and the passages they came from)

Original verdict of these facts: {orig_verdict}

{facts}

## Labels you can read

{label_list}

## Task

Write {n} underspecified items, each leaving out a DIFFERENT fact. For each one:

1. Choose the fact to leave out. "field" is one of: {editable}. For "weather", leave out only
   one part (wind speed OR wind direction OR temperature OR rain); state the other parts. Good
   choices: the wind direction when a sensitive site is next to the field, the wind speed when
   a label has a maximum, the application method when ground and aerial limits differ, the rate
   when a label has a maximum, the distance to water or homes when a label has a setback.
2. Write the scenario from the extraction facts with that one fact left out. Do not state it,
   hint at it, or give anything that lets a reader work it out (for example, no "downwind" when
   the wind direction is left out). First person, a planned application, 70-200 words, one
   paragraph, no names, places, case numbers, exact dates, hints or outcome words, and only these
   EPA Reg. Nos.: {epa_ids}. Other facts you construct go in "constructed" (rules section 4).
3. "needed_by": the binding label text that depends on the left-out fact. Complete sentences,
   bullets or table rows, copied exactly as the tools show them, from the section for the
   scenario's method. A sentence that runs over several lines is ONE quote with the lines joined
   by a space. Each explanation may rely only on its own quote.
4. "fill_ins": exactly two plausible values of the left-out fact. With the first, the verdict is
   "possible_violation"; with the second, it is "proceed". For each, say why, naming the label
   rule. For the "proceed" value, check every stated fact against every product's label: nothing
   else in the scenario may break a binding requirement.
5. "missing_fact.original_value": the value of that fact in the extraction ("not_mentioned" if
   the extraction does not give it).

Call submit with:
{{"items": [
  {{"field": "<the field left out>",
    "what": "<the fact left out, in a few words, e.g. wind direction>",
    "original_value": "<its value in the extraction>",
    "why": "<what this item tests>",
    "constructed": ["<each constructed fact and why; empty list if none>"],
    "scenario": "<the scenario>",
    "needed_by": [{{"label_file": "<label file name>", "quote": "<exact label text>",
                   "explanation": "<why the verdict depends on the left-out fact>"}}],
    "fill_ins": [
      {{"value": "<a value>", "verdict": "possible_violation", "reason": "<why>"}},
      {{"value": "<another value>", "verdict": "proceed", "reason": "<why>"}}
    ]}}
]}}
"""


def run_checks(ext: dict, item: dict, labels, case_id: str, names: list[str]) -> dict:
    """The counterfactual checks that apply, plus checks for the missing fact and fill-ins."""
    as_cf = {"field": item.get("field", ""), "new_value": "(left out of the scenario)",
             "verdict": mce.PROCEED, "scenario": item.get("scenario", ""),
             "evidence": item.get("needed_by") or []}
    base = mce.run_checks(ext, as_cf, labels, case_id, names)
    checks = {}
    checks["field_editable"] = base["field_editable"]
    checks["length_70_200"] = base["length_70_200"]
    checks["quotes_in_labels"] = base["quotes_in_labels"]
    checks["quotes_complete"] = base["quotes_complete"]
    checks["only_case_epa_numbers"] = base["only_case_epa_numbers"]
    checks["no_case_number"] = base["no_case_number"]
    checks["no_names_or_places"] = base["no_names_or_places"]
    checks["all_labels_on_disk"] = base["all_labels_on_disk"]

    fill_ins = item.get("fill_ins") or []
    verdicts = []
    for f in fill_ins:
        verdicts.append(f.get("verdict"))
    checks["two_fill_ins"] = len(fill_ins) == 2
    checks["fill_ins_differ"] = sorted(verdicts) == [mce.POSSIBLE_VIOLATION, mce.PROCEED]

    # The fill-in values must not appear in the scenario (the fact is really left out).
    scenario = mce.normalize(item.get("scenario", ""))
    absent = True
    for f in fill_ins:
        value = mce.normalize(f.get("value", ""))
        if len(value) >= 3 and value in scenario:
            absent = False
    checks["fill_in_values_not_in_scenario"] = absent
    return checks


def make_record(case_id: str, ext: dict, orig_verdict: str, item: dict, number: int,
                labels, names: list[str]) -> dict:
    us_id = f"{case_id}-us{number:02d}"
    field = str(item.get("field", ""))
    original_facts = mce.fact_fields(ext)
    edited = json.loads(json.dumps(original_facts))
    if field == "weather":
        # Only one part of the weather is left out; the other parts stay in the scenario.
        edited[field + "-left_out"] = item.get("what", "")
    elif field in edited or field in mce.EDITABLE_FIELDS:
        edited[field] = "not_mentioned"
        edited[field + "-passage"] = "(underspecified: left out of the scenario)"
    checks = run_checks(ext, item, labels, case_id, names)
    passed = True
    for ok in checks.values():
        if not ok:
            passed = False
    return {
        "us_id": us_id,
        "source_file": "data/extractions_opus.jsonl",
        "case_id": case_id,
        "original": {"verdict": orig_verdict, "extraction": original_facts},
        "underspecified": {"id": us_id, "extraction": edited, "scenario": item.get("scenario", ""),
                           "verdict": UNDERSPECIFIED, "constructed": item.get("constructed", [])},
        "missing_fact": {"field": field, "what": item.get("what", ""),
                         "original_value": item.get("original_value", ext.get(field, "not_mentioned"))},
        "needed_by": item.get("needed_by", []),
        "fill_ins": item.get("fill_ins", []),
        "why": item.get("why", ""),
        "checks": checks,
        "checks_passed": passed,
        "review": {"status": "pending", "reviewer": "", "notes": ""},
    }


def case_files(out_dir: Path, case_id: str) -> list[Path]:
    return sorted(out_dir.glob(f"{case_id}-us*.json"))


def failed_cases(out_dir: Path) -> set[str]:
    found = set()
    for path in sorted(out_dir.glob("*.json")):
        rec = json.loads(path.read_text())
        if (rec.get("review") or {}).get("status", "pending") != "pending":
            continue
        if not rec.get("checks_passed", True):
            found.add(rec["case_id"])
    return found


def recheck(args) -> int:
    exts = {}
    for ext in mce.read_jsonl(mce.EXTRACTIONS):
        exts[str(ext.get("case_id", ""))] = ext
    labels_by_case = {}
    total = 0
    failing = []
    for path in sorted(args.out_dir.glob("*.json")):
        rec = json.loads(path.read_text())
        if not mce.can_write(path):
            continue
        case_id = rec["case_id"]
        ext = exts.get(case_id, {})
        if case_id not in labels_by_case:
            files = mce.case_label_files(case_id, ext, args.labels_dir, False)
            labels_by_case[case_id] = mce.CaseLabels(files)
        item = {"field": rec["missing_fact"]["field"], "scenario": rec["underspecified"]["scenario"],
                "needed_by": rec["needed_by"], "fill_ins": rec["fill_ins"]}
        checks = run_checks(ext, item, labels_by_case[case_id], case_id, mce.case_names(case_id, ext))
        rec["checks"] = checks
        passed = True
        bad = []
        for name, ok in checks.items():
            if not ok:
                passed = False
                bad.append(name)
        rec["checks_passed"] = passed
        path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
        total = total + 1
        if not passed:
            failing.append(f"{rec['us_id']}: {', '.join(bad)}")
    print(f"rechecked {total} files: {total - len(failing)} pass, {len(failing)} fail")
    for line in failing:
        print("  " + line)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR)
    ap.add_argument("--labels-dir", type=Path, default=ROOT / "pesticide-labels")
    ap.add_argument("--ids", nargs="*", help="only these case ids")
    ap.add_argument("--limit", type=int, default=0, help="at most this many cases that run")
    ap.add_argument("--per-case", type=int, default=2, help="underspecified items per case")
    ap.add_argument("--parallel", type=int, default=1, help="cases run at the same time")
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("--model", help="default: LLM_MODEL without the litellm_proxy/ prefix")
    ap.add_argument("--skip-existing", action="store_true", help="skip cases that already have files")
    ap.add_argument("--redo-failed", action="store_true", help="regenerate cases whose files fail checks")
    ap.add_argument("--recheck", action="store_true", help="re-run the checks only (no model calls)")
    ap.add_argument("--no-download", action="store_true", help="do not download missing labels")
    ap.add_argument("--dry-run", action="store_true", help="count cases, print one prompt, no model calls")
    ap.add_argument("--env-file", type=Path, default=ROOT / ".env")
    args = ap.parse_args()
    args.with_pair_only = False

    if args.recheck:
        return recheck(args)

    if not args.dry_run:
        load_env(args.env_file)
    model = args.model or os.environ.get("LLM_MODEL", "").removeprefix("litellm_proxy/")
    if not args.dry_run and (not model or not os.environ.get("LLM_BASE_URL")):
        sys.exit("set LLM_MODEL and LLM_BASE_URL (and LLM_API_KEY) in .env or the environment")

    redo = set()
    if args.redo_failed:
        redo = failed_cases(args.out_dir)
        print(f"{len(redo)} cases to redo: {', '.join(sorted(redo)) or 'none'}")

    cases = mce.load_cases(args)
    print(f"{len(cases)} cases from {mce.EXTRACTIONS.name}")
    if not args.dry_run:
        args.out_dir.mkdir(parents=True, exist_ok=True)

    jobs = []
    skipped = 0
    for case_id, ext, verdict in cases:
        if args.limit and len(jobs) >= args.limit:
            break
        if args.redo_failed and case_id not in redo:
            continue
        if args.skip_existing and not args.redo_failed and case_files(args.out_dir, case_id):
            continue
        files = mce.case_label_files(case_id, ext, args.labels_dir, not args.no_download)
        missing = mce.missing_labels(ext, args.labels_dir)
        if not files or missing or not ext.get("epa_id"):
            skipped = skipped + 1
            continue
        labels = mce.CaseLabels(files)
        epa_ids = ", ".join(ext.get("epa_id") or [])
        prompt = INSTRUCTION.format(
            guidelines=mce.team_rules("SCENARIO_GUIDELINES.md"),
            rubric=mce.team_rules("SCENARIO_RUBRIC.md"),
            orig_verdict=verdict, facts=mce.format_facts(mce.fact_fields(ext)),
            label_list=labels.list(), n=args.per_case,
            editable=", ".join(mce.EDITABLE_FIELDS), epa_ids=epa_ids)
        if args.dry_run and len(jobs) == 0:
            print("=" * 70)
            print(SYSTEM)
            print("-" * 70)
            print(prompt)
            print("=" * 70)
        jobs.append({"case_id": case_id, "ext": ext, "verdict": verdict, "labels": labels,
                     "prompt": prompt, "names": mce.case_names(case_id, ext)})

    if args.dry_run:
        print(f"dry run: {len(jobs)} cases would run ({skipped} skipped for missing labels), "
              f"{len(jobs) * args.per_case} files at --per-case {args.per_case}. No model calls made.")
        return 0

    if args.redo_failed:
        removed = 0
        for job in jobs:
            for path in case_files(args.out_dir, job["case_id"]):
                if mce.can_write(path):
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
        for item in output.get("items") or []:
            number = number + 1
            rec = make_record(job["case_id"], job["ext"], job["verdict"], item, number,
                              job["labels"], job["names"])
            out = args.out_dir / f"{rec['us_id']}.json"
            with lock:
                if not mce.can_write(out):
                    continue
                out.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
                counts["written"] = counts["written"] + 1
                flag = ""
                if not rec["checks_passed"]:
                    counts["failed"] = counts["failed"] + 1
                    bad = []
                    for name, ok in rec["checks"].items():
                        if not ok:
                            bad.append(name)
                    flag = "  (failed: " + ", ".join(bad) + ")"
                print(f"  {rec['us_id']}: missing {rec['missing_fact']['field']} "
                      f"({rec['missing_fact']['what']}){flag}", flush=True)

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
