"""Build Harbor tasks for the three stages of the pipeline.

  extraction   one task per case record     data/cases/*.txt          -> datasets/extraction/<id>
  scenario     one task per extracted case  extractions JSONL         -> datasets/scenario/<id>
  compliance   one task per scenario        scenarios/ pair files     -> datasets/compliance/<id>

Pipeline:  extraction --(scripts/collect.py)--> extractions.jsonl
           scenario   --(scripts/collect.py --to-dir scenarios)--> scenarios/<pair_id>.json
           compliance (the benchmark itself)

Usage:
  python scripts/build_tasks.py extraction [--ids PS24-0270 ...] [--limit N]
  python scripts/build_tasks.py scenario   [--extractions data/annotations.jsonl] [--select applied]
  python scripts/build_tasks.py compliance [--scenarios scenarios/] [--status approved]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASKS_DIR = ROOT / "tasks"
LABELS_DIR = ROOT / "pesticide-labels"
CASES_DIR = ROOT / "data" / "cases"
ANNOTATIONS = ROOT / "data" / "annotations.jsonl"
INSTRUCTIONS = ROOT / "instructions"
DATASETS = ROOT / "datasets"

TEXT_SUFFIXES = {".md", ".toml", ".sh", ".py", ".json", ".txt", ""}
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
NM = "not_mentioned"

# Benchmark verdicts. Items are planning questions ("can I go ahead?"):
#   possible_violation  as described, the application would go against a label requirement
#   proceed             everything described is allowed by the labels
# Older labels (violation / no_violation, ...) are mapped onto these.
POSSIBLE_VIOLATION, PROCEED = "possible_violation", "proceed"
VIOLATION = {"possible_violation", "possible violation", "violation", "violates", "violated",
             "yes", "true", "1", "cited", "not comply"}
NO_VIOLATION = {
    "proceed", "no_violation", "no violation", "no-violation", "not_violation", "compliant",
    "complies", "comply", "does_not_violate", "no", "false", "0",
}


# --------------------------------------------------------------------------- helpers
def normalize_verdict(value) -> str:
    v = str(value).strip().lower()
    if v in VIOLATION:
        return POSSIBLE_VIOLATION
    if v in NO_VIOLATION:
        return PROCEED
    raise ValueError(f"unrecognized verdict: {value!r}")


def slugify(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", str(s)).strip("-").lower()
    return s or "task"


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open() as f:
        for lineno, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as e:
                sys.exit(f"{path}:{lineno}: invalid JSON ({e}); "
                         "backslashes (e.g. LaTeX) must be escaped as \\\\")
    return rows


def link_or_copy(src: str, dst: str) -> None:
    """Hard-link (labels are large and shared by many tasks), fall back to copy."""
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def render(text: str, values: dict, path: Path) -> str:
    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in values:
            raise KeyError(f"{path}: no value for placeholder {{{{{key}}}}}")
        return str(values[key])
    return PLACEHOLDER.sub(sub, text)


def instantiate(kind: str, task_id: str, out_dir: Path, values: dict) -> Path:
    """Copy tasks/<kind>/ to out_dir/<task_id>/ and fill {{placeholders}}."""
    task_dir = out_dir / task_id
    if task_dir.exists():
        shutil.rmtree(task_dir)
    shutil.copytree(TASKS_DIR / kind, task_dir, ignore=shutil.ignore_patterns(".*", "__pycache__"))
    values = {"author_name": "", "task_id": task_id, **values}
    for path in task_dir.rglob("*"):
        if path.is_file() and path.suffix in TEXT_SUFFIXES:
            path.write_text(render(path.read_text(), values, path))
    for script in ("solution/solve.sh", "tests/test.sh"):
        if (task_dir / script).exists():
            (task_dir / script).chmod(0o755)
    return task_dir


def epa_key(epa_id: str) -> str | None:
    """'432-1565' / '83100-8-83979' -> '000432-01565' (PPLS filename prefix)."""
    parts = re.findall(r"\d+", str(epa_id))
    if len(parts) < 2:
        return None
    return f"{int(parts[0]):06d}-{int(parts[1]):05d}"


def copy_labels(dst: Path, labels_dir: Path, epa_ids: list[str] | None = None) -> list[str]:
    """Link labels into dst. With epa_ids, only labels whose filename matches them."""
    dst.mkdir(parents=True, exist_ok=True)
    keys = None if epa_ids is None else {k for k in map(epa_key, epa_ids) if k}
    linked = []
    for p in sorted(labels_dir.iterdir()):
        if p.name.startswith(".") or not p.is_file():
            continue
        if keys is not None and p.name[:12] not in keys:
            continue
        link_or_copy(str(p), str(dst / p.name))
        linked.append(p.name)
    return linked


def case_files(cases_dir: Path) -> dict[str, Path]:
    return {p.stem: p for p in sorted(cases_dir.glob("*.txt"))}


GENERIC_NAME_TOKENS = {
    "inc", "llc", "co", "corp", "company", "the", "of", "and", "services", "service", "svcs",
    "lawn", "care", "pest", "control", "landscaping", "landscape", "farm", "farms", "ag",
    "spray", "cooperative", "coop", "co-op", "county", "city", "town", "indiana", "department",
    "dept", "transportation", "state", "school", "schools", "church", "university", "tree",
    "green", "golf", "club", "apartments", "management", "solutions", "group", "enterprises",
    "mr", "mrs", "ms", "dr", "jr", "sr", "center", "anonymous", "agri", "bug", "blue",
    "home", "homes", "property", "properties", "supply", "products", "chemical", "plus",
}
NAME_LINE = re.compile(
    r"(Complainant|Respondent|Assigned To|Submitted By|Certified Applicator|Applicator)"
    r"[ \t]*:?[ \t]{2,}([A-Z][^\n]*?)[ \t]*$",
    re.M,
)


def forbidden_names(record: str) -> list[str]:
    """Names of people/businesses in the record that must not appear in a scenario."""
    names: set[str] = set()
    for _, raw in NAME_LINE.findall(record):
        name = re.sub(r"\(.*?\)", "", raw).strip(" ,.")
        if (not name or re.search(r"\d", name) or len(name) < 4
                or name.lower() in {"system", "unknown", "none", "n/a"}):
            continue
        names.add(name)
        toks = [t for t in re.findall(r"[A-Za-z][A-Za-z'\-]+", name)]
        distinctive = [t for t in toks if t.lower() not in GENERIC_NAME_TOKENS and len(t) >= 3]
        is_business = len(distinctive) < len(toks) or len(toks) > 4
        if distinctive:
            # Person: surname. Business: first distinctive token (e.g. "Deangelo").
            names.add(distinctive[0] if is_business else distinctive[-1])
    return sorted(names, key=str.lower)


GENERIC_PLACE_TOKENS = {
    "indiana", "in", "county", "co", "township", "twp", "city", "town", "of", "the", "and",
    "road", "rd", "street", "st", "avenue", "ave", "highway", "hwy", "state", "us", "sr",
    "north", "south", "east", "west", "near", "not_mentioned", "unclear", "usa",
}


def forbidden_places(ext: dict) -> list[str]:
    """Town / county words from the extraction's location (scenarios give a region only)."""
    loc = str(ext.get("location") or "")
    toks = re.findall(r"[A-Za-z][A-Za-z'\-]+", loc)
    return sorted({t for t in toks if t.lower() not in GENERIC_PLACE_TOKENS and len(t) >= 3
                   and t[0].isupper()}, key=str.lower)


# --------------------------------------------------------------------------- builders
def build_extraction(args) -> int:
    cases = case_files(args.cases_dir)
    refs = {r["case_id"]: r for r in read_jsonl(args.annotations)} if args.annotations.exists() else {}
    ids = args.ids or list(cases)
    guidelines = (INSTRUCTIONS / "EXTRACTION_GUIDELINES.md").read_text()
    n = 0
    for case_id in ids[: args.limit or None]:
        if case_id not in cases:
            sys.exit(f"no case record for {case_id} in {args.cases_dir}")
        task_dir = instantiate("extraction", slugify(case_id), args.output_dir,
                               {"guidelines": guidelines, "case_id": case_id})
        case_dir = task_dir / "environment" / "case"
        case_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cases[case_id], case_dir / "record.txt")
        if case_id in refs:
            for d in ("tests", "solution"):
                (task_dir / d / "reference.json").write_text(json.dumps(refs[case_id], indent=2) + "\n")
        n += 1
    return n


def scenario_target(ext: dict, select: str) -> str | None:
    """Which verdict a scenario seeded from this extraction should have (None = skip)."""
    applied = any(str(ext.get(k, NM)) not in (NM, "") for k in
                  ("application_site", "application_date", "application_method"))
    av = str(ext.get("application_violation", "")).lower()
    if av == "yes":
        return POSSIBLE_VIOLATION
    if select == "violations":
        return None
    if str(ext.get("verdict", "")).lower() == "no_violation" and (applied or select == "all"):
        return PROCEED
    return None


def build_scenario(args) -> int:
    cases = case_files(args.cases_dir)
    guidelines = (INSTRUCTIONS / "SCENARIO_GUIDELINES.md").read_text()
    rubric = (INSTRUCTIONS / "SCENARIO_RUBRIC.md").read_text()
    n = skipped = 0
    for ext in read_jsonl(args.extractions):
        case_id = ext.get("case_id")
        if args.ids and case_id not in args.ids:
            continue
        target = scenario_target(ext, args.select)
        if target is None or case_id not in cases:
            skipped += 1
            continue
        twin = PROCEED if target == POSSIBLE_VIOLATION else POSSIBLE_VIOLATION
        task_dir = instantiate("scenario", slugify(case_id), args.output_dir,
                               {"guidelines": guidelines, "rubric": rubric,
                                "case_id": case_id, "target_verdict": target,
                                "twin_verdict": twin})
        env = task_dir / "environment"
        (env / "case").mkdir(parents=True, exist_ok=True)
        record = cases[case_id].read_text(errors="ignore")
        shutil.copy2(cases[case_id], env / "case" / "record.txt")
        (env / "case" / "extraction.json").write_text(json.dumps(ext, indent=2) + "\n")
        # Copies for the verifier's rubric judge (tests/ is mounted only at verify time).
        shutil.copy2(cases[case_id], task_dir / "tests" / "record.txt")
        (task_dir / "tests" / "extraction.json").write_text(json.dumps(ext, indent=2) + "\n")
        (task_dir / "tests" / "rubric.md").write_text(rubric)
        (task_dir / "tests" / "guidelines.md").write_text(guidelines)
        labels = copy_labels(env / "pesticide-labels", args.labels_dir, ext.get("epa_id") or [])
        (env / "pesticide-labels" / ".keep").touch()  # COPY needs the dir even if empty
        spec = {
            "case_id": case_id,
            "target_verdict": target,
            "twin_verdict": twin,
            "allowed_epa_ids": ext.get("epa_id") or [],
            "forbidden_names": forbidden_names(record),
            "forbidden_places": forbidden_places(ext),
            "labels": labels,
        }
        (task_dir / "tests" / "spec.json").write_text(json.dumps(spec, indent=2) + "\n")
        n += 1
        if args.limit and n >= args.limit:
            break
    print(f"skipped {skipped} extractions (no application facts / not selected / no record)")
    return n


def read_scenarios(path: Path, status: str | None) -> list[tuple[str, dict]]:
    """Scenario items as (source, row). `path` is a directory of pair files
    (<pair_id>.json: {"pair_id", "review": {"status"}, "items": [...]}) or a JSONL file
    with one item per row. `status` keeps only pair files with that review status."""
    if path.is_dir():
        rows = []
        for f in sorted(path.glob("*.json")):
            try:
                doc = json.loads(f.read_text())
            except json.JSONDecodeError as e:
                sys.exit(f"{f}: invalid JSON ({e})")
            review = str((doc.get("review") or {}).get("status", "pending"))
            if status and review != status:
                continue
            for j, it in enumerate(doc.get("items") or []):
                rows.append((f"{f} item {j + 1}",
                             {"pair_id": doc.get("pair_id"), "review_status": review, **it}))
        return rows
    if status:
        sys.exit("--status needs a directory of pair files, not a JSONL")
    return [(f"{path} row {i + 1}", r) for i, r in enumerate(read_jsonl(path))]


def build_compliance(args) -> int:
    seen = set()
    n = 0
    for i, (where, rec) in enumerate(read_scenarios(args.scenarios, args.status)):
        missing = {"scenario", "verdict"} - rec.keys()
        if missing:
            sys.exit(f"{where}: missing keys {sorted(missing)}")
        task_id = slugify(rec["id"]) if "id" in rec else f"task-{i:04d}"
        if task_id in seen:
            sys.exit(f"{where}: duplicate task id {task_id!r}")
        seen.add(task_id)
        extra = {k: v for k, v in rec.items() if isinstance(v, (str, int, float))}
        try:
            values = {**extra, "scenario": str(rec["scenario"]).strip(),
                      "verdict": normalize_verdict(rec["verdict"])}
            task_dir = instantiate("compliance", task_id, args.output_dir, values)
        except (KeyError, ValueError) as e:
            sys.exit(f"{where}: {e}")
        (task_dir / "tests" / "expected.json").write_text(
            json.dumps({"verdict": values["verdict"]}, indent=2) + "\n")
        copy_labels(task_dir / "environment" / "pesticide-labels", args.labels_dir)
        n += 1
    return n


# --------------------------------------------------------------------------- CLI
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="kind", required=True)

    def common(p, default_out):
        p.add_argument("--output-dir", type=Path, default=DATASETS / default_out)
        p.add_argument("--labels-dir", type=Path, default=LABELS_DIR)
        p.add_argument("--cases-dir", type=Path, default=CASES_DIR)
        p.add_argument("--ids", nargs="*", help="only these case ids")
        p.add_argument("--limit", type=int, default=0)
        p.add_argument("--keep", action="store_true", help="don't clear the output dir first")

    p = sub.add_parser("extraction", help="one task per case record")
    common(p, "extraction")
    p.add_argument("--annotations", type=Path, default=ANNOTATIONS,
                   help="reference annotations used for scoring (optional)")

    p = sub.add_parser("scenario", help="one task per extracted case")
    common(p, "scenario")
    p.add_argument("--extractions", type=Path, default=ANNOTATIONS,
                   help="extractions JSONL (reference annotations or scripts/collect.py output)")
    p.add_argument("--select", choices=["violations", "applied", "all"], default="applied",
                   help="violations: application_violation=yes only; applied: also no_violation "
                        "cases with application details; all: every no_violation case too")

    p = sub.add_parser("compliance", help="one task per scenario")
    common(p, "compliance")
    p.add_argument("--scenarios", type=Path, default=ROOT / "scenarios",
                   help="directory of pair files (<pair_id>.json) or a JSONL of items")
    p.add_argument("--status", help="only pair files with this review status (e.g. approved)")

    args = ap.parse_args()
    if not args.keep and args.output_dir.exists():
        shutil.rmtree(args.output_dir)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    n = {"extraction": build_extraction, "scenario": build_scenario,
         "compliance": build_compliance}[args.kind](args)
    print(f"wrote {n} {args.kind} tasks to {args.output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
