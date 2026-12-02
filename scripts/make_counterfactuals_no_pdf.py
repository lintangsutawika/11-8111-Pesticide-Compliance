"""Make counterfactual examples WITHOUT reading label PDFs.

Same output format as scripts/make_counterfactuals.py, and it reuses that script's code
(it imports it; nothing is copied). The differences:

  - no label PDFs are read or downloaded
  - one model call per item, no tools
  - the model sees only the label quotes saved in the pair file, and every quote it cites
    must be one of those saved quotes (the check is still named "quotes_in_labels"; here
    it means "found in the pair's saved quotes for that label file")

Write to a different folder than the PDF run, so the two stay apart.

Usage:
  python3 scripts/make_counterfactuals_no_pdf.py --out-dir counterfactuals_no_pdf
         [--per-item 2] [--ids PS22-0139 ...] [--limit N] [--model MODEL]
         [--with-extractions] [--allow-underspecified] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from write_scenarios import chat, load_env  # noqa: E402
import build_tasks as bt  # noqa: E402
import make_counterfactuals as mc  # noqa: E402

SYSTEM = """You make counterfactual test items for a pesticide label compliance benchmark.
You are given one reviewed benchmark item and the label quotes saved with its pair. You
change ONE fact in the item's scenario and decide the new verdict using only those label
quotes. Answer with JSON only."""

# The PDF script's task text, with the label-reading parts replaced.
CHANGES = [
    ("## Label quotes the reviewers used for this pair (a starting point)",
     "## Label quotes you may use (saved with this pair; quote them exactly)"),
    ("## Labels you can read\n\n{label_list}\n\n", ""),
    ("4. Decide the new verdict from the FULL label text (search the labels; do not rely only on\n"
     "   the quotes above, because the change may meet a rule nobody quoted yet):",
     "4. Decide the new verdict from the label quotes above only:"),
    ("7. Every evidence quote must be copied exactly from a label, as the tools show it.",
     "7. Every evidence quote must be copied exactly from the label quotes above."),
    ("Call submit with:", "Return JSON:"),
]


def instruction_template() -> str:
    text = mc.INSTRUCTION
    for old, new in CHANGES:
        if old not in text:
            sys.exit(f"make_counterfactuals.py task text changed; cannot find: {old[:60]!r}")
        text = text.replace(old, new)
    return text


class SavedQuotes:
    """Stands in for the label text: for each label file, only the quotes saved in the pair."""

    def __init__(self, quotes: list[dict]):
        self.by_file = {}
        for q in quotes:
            name = os.path.basename(q["label_file"])
            if name not in self.by_file:
                self.by_file[name] = []
            self.by_file[name].append(q["quote"])

    def full_text(self, name: str) -> str:
        parts = self.by_file.get(name, [])
        return mc.normalize(" || ".join(parts))


def build_prompt(template: str, item: dict, quotes: list[dict], ext: dict | None, n: int,
                 allow_underspecified: bool) -> str:
    rule = ""
    if allow_underspecified:
        rule = ('\n   "underspecified" if the edit removes a fact a label requirement needs, so '
                "the verdict cannot be decided.")
    edit_types = mc.EDIT_TYPES if allow_underspecified else ["alter", "add"]
    return template.format(
        item_id=item["id"], verdict=item["verdict"], scenario=item["scenario"],
        quotes=mc.format_quotes(quotes), facts=mc.format_facts(ext),
        n=n, edit_types=", ".join(edit_types), underspecified_rule=rule)


def parse_json(text: str) -> dict:
    """Take the JSON object out of a model reply (it may be inside ``` fences)."""
    text = text.strip()
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if match:
        text = match.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in the reply")
    return json.loads(text[start:end + 1])


def ask_model(model: str, prompt: str) -> list[dict]:
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
    reply = chat(model, messages, None)
    content = reply["choices"][0]["message"].get("content") or ""
    return parse_json(content).get("counterfactuals") or []


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenarios", type=Path, default=ROOT / "scenarios")
    ap.add_argument("--status", default="approved", help="only pair files with this review status")
    ap.add_argument("--out-dir", type=Path, required=True,
                    help="output folder, e.g. counterfactuals_no_pdf (keep it apart from the PDF run)")
    ap.add_argument("--ids", nargs="*", help="only these pair ids, e.g. PS22-0139")
    ap.add_argument("--limit", type=int, default=0, help="at most this many pairs")
    ap.add_argument("--per-item", type=int, default=2, help="counterfactuals asked per item")
    ap.add_argument("--model", help="default: LLM_MODEL without the litellm_proxy/ prefix")
    ap.add_argument("--with-extractions", action="store_true",
                    help="also show the case's facts from data/extractions_opus.jsonl as context")
    ap.add_argument("--allow-underspecified", action="store_true",
                    help="also allow removing a deciding fact, with the verdict 'underspecified'")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the prompt for the first item and stop (no model calls, no files)")
    ap.add_argument("--env-file", type=Path, default=ROOT / ".env")
    args = ap.parse_args()

    template = instruction_template()
    allowed_verdicts = [mc.POSSIBLE_VIOLATION, mc.PROCEED]
    if args.allow_underspecified:
        allowed_verdicts.append(mc.UNDERSPECIFIED)

    extractions = {}
    if args.with_extractions:
        extractions = mc.load_extractions()
    pairs = mc.load_pairs(args.scenarios, args.status)
    if args.ids:
        wanted = set()
        for i in args.ids:
            wanted.add(i.upper())
        kept = []
        for path, doc in pairs:
            if str(doc.get("pair_id", "")).upper() in wanted:
                kept.append((path, doc))
        pairs = kept
    if args.limit:
        pairs = pairs[:args.limit]
    print(f"{len(pairs)} pair files with status '{args.status}'")

    if not args.dry_run:
        load_env(args.env_file)
    model = args.model or os.environ.get("LLM_MODEL", "").removeprefix("litellm_proxy/")
    if not args.dry_run and (not model or not os.environ.get("LLM_BASE_URL")):
        sys.exit("set LLM_MODEL and LLM_BASE_URL (and LLM_API_KEY) in .env or the environment")

    if not args.dry_run:
        args.out_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    kept_reviewed = 0
    failed_checks = 0
    errors = 0

    for path, doc in pairs:
        case_id = str(doc.get("source_case") or doc.get("pair_id"))
        quotes = mc.pair_quotes(doc)
        saved = SavedQuotes(quotes)
        ext = None
        if args.with_extractions:
            ext = extractions.get(case_id.upper(), {})

        record_file = ROOT / "data" / "cases" / f"{case_id}.txt"
        names = []
        if record_file.is_file():
            names = bt.forbidden_names(record_file.read_text(errors="ignore"))
        if ext:
            for place in bt.forbidden_places(ext):
                if place.lower() not in mc.item_text_lower(doc):
                    names.append(place)
        source_file = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)

        for item in doc.get("items") or []:
            prompt = build_prompt(template, item, quotes, ext, args.per_item,
                                  args.allow_underspecified)
            if args.dry_run:
                print("=" * 70)
                print(SYSTEM)
                print("-" * 70)
                print(prompt)
                return 0
            try:
                cfs = ask_model(model, prompt)
            except Exception as e:
                errors = errors + 1
                print(f"  {item['id']}: model error: {e}")
                continue
            number = 0
            for cf in cfs:
                number = number + 1
                rec = mc.make_record(source_file, item, cf, number, saved, case_id, names,
                                     allowed_verdicts)
                out = args.out_dir / f"{rec['cf_id']}.json"
                if not mc.can_write(out):
                    kept_reviewed = kept_reviewed + 1
                    continue
                out.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
                written = written + 1
                if not rec["checks_passed"]:
                    failed_checks = failed_checks + 1
                flag = "" if rec["checks_passed"] else "  (failed checks)"
                print(f"  {rec['cf_id']}: {rec['variable']} {rec['edit_type']}, "
                      f"label_changed={rec['label_changed']}{flag}")

    print(f"wrote {written} files to {args.out_dir} "
          f"({failed_checks} failed checks, {kept_reviewed} already reviewed and left alone, "
          f"{errors} model errors)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
