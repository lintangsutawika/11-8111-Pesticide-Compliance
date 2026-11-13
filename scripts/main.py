"""Generate Harbor tasks from a JSONL of scenarios.

Each JSONL line must have:
  - "scenario": free-text description of what was done with the pesticide
  - "verdict":  whether it violates the label. Accepted values (case-insensitive):
                violation / violates / yes / true / 1            -> "violation"
                no_violation / no violation / compliant / no / false / 0 -> "no_violation"
Optional:
  - "id": used as the task directory name (default: task-0000, task-0001, ...)
  - any other string field can be referenced in the template as {{field}}

Usage:
  python scripts/main.py scenarios.jsonl --output-dir tasks/
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT / "task-template"
LABELS_DIR = ROOT / "pesticide-labels"

VIOLATION = {"violation", "violates", "violated", "yes", "true", "1"}
NO_VIOLATION = {
    "no_violation", "no violation", "no-violation", "not_violation", "compliant",
    "complies", "does_not_violate", "no", "false", "0",
}
TEXT_SUFFIXES = {".md", ".toml", ".sh", ".py", ".json", ".txt", ""}
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def normalize_verdict(value) -> str:
    v = str(value).strip().lower()
    if v in VIOLATION:
        return "violation"
    if v in NO_VIOLATION:
        return "no_violation"
    raise ValueError(f"unrecognized verdict: {value!r}")


def slugify(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", str(s)).strip("-").lower()
    return s or "task"


def render(text: str, values: dict, path: Path) -> str:
    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in values:
            raise KeyError(f"{path}: no value for placeholder {{{{{key}}}}}")
        return str(values[key])
    return PLACEHOLDER.sub(sub, text)


def build_task(record: dict, task_id: str, out_dir: Path, labels_dir: Path,
               extra: dict) -> Path:
    task_dir = out_dir / task_id
    if task_dir.exists():
        shutil.rmtree(task_dir)
    shutil.copytree(TEMPLATE_DIR, task_dir)

    values = {**extra, **{k: v for k, v in record.items() if isinstance(v, (str, int, float))}}
    values["scenario"] = str(record["scenario"]).strip()
    values["verdict"] = normalize_verdict(record["verdict"])
    values["task_id"] = task_id

    for path in task_dir.rglob("*"):
        if path.is_file() and path.suffix in TEXT_SUFFIXES:
            path.write_text(render(path.read_text(), values, path))

    # Ground truth lives only in tests/ (mounted at verification time).
    (task_dir / "tests" / "expected.json").write_text(
        json.dumps({"verdict": values["verdict"]}, indent=2) + "\n"
    )

    # Label documents -> Docker build context.
    dst = task_dir / "environment" / "pesticide-labels"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(labels_dir, dst, ignore=shutil.ignore_patterns(".*"))

    for script in ("solution/solve.sh", "tests/test.sh"):
        (task_dir / script).chmod(0o755)
    return task_dir


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jsonl", type=Path, help="input JSONL with 'scenario' and 'verdict'")
    ap.add_argument("--output-dir", type=Path, default=ROOT / "tasks")
    ap.add_argument("--labels-dir", type=Path, default=LABELS_DIR)
    ap.add_argument("--author-name", default="")
    args = ap.parse_args()

    if not args.labels_dir.is_dir():
        sys.exit(f"labels dir not found: {args.labels_dir}")
    if not any(p for p in args.labels_dir.iterdir() if not p.name.startswith(".")):
        print(f"warning: {args.labels_dir} is empty", file=sys.stderr)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    extra = {"author_name": args.author_name}
    seen = set()
    n = 0
    with args.jsonl.open() as f:
        for lineno, line in enumerate(f, 1):
            if not line.strip():
                continue
            record = json.loads(line)
            missing = {"scenario", "verdict"} - record.keys()
            if missing:
                sys.exit(f"line {lineno}: missing keys {sorted(missing)}")
            task_id = slugify(record["id"]) if "id" in record else f"task-{n:04d}"
            if task_id in seen:
                sys.exit(f"line {lineno}: duplicate task id {task_id!r}")
            seen.add(task_id)
            try:
                build_task(record, task_id, args.output_dir, args.labels_dir, extra)
            except (KeyError, ValueError) as e:
                sys.exit(f"line {lineno}: {e}")
            n += 1

    print(f"wrote {n} tasks to {args.output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
