"""Make counterfactual examples from reviewed scenario pairs.

Reads the approved pair files in scenarios/ (never changes them). For each item, a model
reads the full text of that item's pesticide labels (the same label PDFs the compliance
benchmark gives the model under test), changes ONE fact in the scenario, and decides the
new verdict from the labels. Every new example is saved as its own file:

  counterfactuals/<cf_id>.json
    cf_id            e.g. PS22-0139-cf01 (the original keeps its own id)
    source_file      the pair file it came from
    source_item      the id of the original item
    original         the original item, copied unchanged (id, scenario, verdict, evidence)
    counterfactual   the new item, in the same style (id, scenario, verdict, evidence)
    diff             computed by this script from the two scenario texts
    variable         which fact was edited
    edit_type        alter / add / remove
    change           what changed, before -> after (as the model states it)
    why              why this counterfactual was made
    label_changed    true if the new verdict differs from the original verdict
    label_reason     why the label did or did not change
    checks           automatic checks run by this script
    checks_passed    true only if every check passed
    review           {"status": "pending", ...} for the human check

Labels: the files cited in the pair's evidence, plus any label in pesticide-labels/ whose
EPA number appears in the pair's scenarios. They are read with the same tools the scenario
writer uses (scripts/write_scenarios.py: list_labels, search_label, read_label; needs
pdftotext). A cited label that is not in pesticide-labels/ is downloaded from EPA PPLS
first (one file at a time, with a pause; pesticide-labels/ is gitignored). With
--no-download, a pair with a missing label is skipped instead.

A file whose review status is not "pending" is never overwritten.

Usage:
  python3 scripts/make_counterfactuals.py [--per-item 2] [--ids PS22-0139 ...] [--limit N]
         [--model MODEL] [--out-dir counterfactuals] [--labels-dir pesticide-labels]
         [--with-extractions] [--allow-underspecified] [--no-download] [--dry-run]
         [--parallel N] [--skip-existing] [--recheck]

Credentials and model come from .env (LLM_BASE_URL, LLM_API_KEY, LLM_MODEL), as in
scripts/write_scenarios.py.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf_pool
import difflib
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
from write_scenarios import Labels, agent_loop, load_env  # noqa: E402
import build_tasks as bt  # noqa: E402

POSSIBLE_VIOLATION = "possible_violation"
PROCEED = "proceed"
UNDERSPECIFIED = "underspecified"

EDIT_TYPES = ["alter", "add", "remove"]

PPLS = "https://www3.epa.gov/pesticides/chem_search/ppls/"
DOWNLOAD_PAUSE = 2.0  # seconds between label downloads

# A counterfactual is a small edit. More changed words than this is flagged.
MAX_CHANGED_WORDS = 30

SYSTEM = """You make counterfactual test items for a pesticide label compliance benchmark.
You cannot run commands. Read the pesticide labels with the tools list_labels, search_label
and read_label, and quote label text exactly as the tools show it. When you are done, call
submit with the output JSON object."""

INSTRUCTION = """## The original item

id: {item_id}
verdict: {verdict}
scenario:
{scenario}

## Label quotes the reviewers used for this pair (a starting point)

{quotes}
{facts}
## Labels you can read

{label_list}

## Task

Write up to {n} counterfactual versions of the scenario above. For each one:

1. Change exactly ONE fact in the scenario (for example wind speed, wind direction, a
   nearby sensitive area, distance, rate, method, timing, crop or site, temperature).
   Edit types: {edit_types}.
2. Name the fact you changed in "variable" (a short name, e.g. wind_direction).
3. Keep every other word of the scenario the same where possible. Keep the same voice
   and the closing question.
4. Decide the new verdict from the FULL label text (search the labels; do not rely only on
   the quotes above, because the change may meet a rule nobody quoted yet):
   "possible_violation" if the planned application would go against a label requirement,
   "proceed" if everything described is allowed by the labels.{underspecified_rule}
5. Make at least one counterfactual that changes the verdict and, if possible, one that
   keeps it (the fact changes, but stays on the same side of the label rule).
6. Do not add names, case numbers, dates, or EPA numbers that are not in the original.
7. Every evidence quote must be copied exactly from a label, as the tools show it.

Call submit with:
{{"counterfactuals": [
  {{"variable": "<short name of the fact you changed>",
    "edit_type": "<alter|add|remove>",
    "change": "<what changed: before -> after>",
    "why": "<what this counterfactual tests>",
    "scenario": "<the full new scenario text>",
    "verdict": "<new verdict>",
    "label_reason": "<why the verdict did or did not change, citing the label>",
    "evidence": [{{"label_file": "<label file name>", "quote": "<exact label text>",
                  "explanation": "<how the quote applies to the new scenario>"}}]}}
]}}
"""


# --------------------------------------------------------------------------- reading
def read_jsonl(path: Path) -> list[dict]:
    rows = []
    if not path.is_file():
        return rows
    for line in path.read_text().splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def load_extractions() -> dict:
    """case_id -> extraction, from data/extractions_opus.jsonl only."""
    found = {}
    for row in read_jsonl(ROOT / "data" / "extractions_opus.jsonl"):
        found[row["case_id"].upper()] = row
    return found


def load_pairs(scenarios_dir: Path, status: str) -> list[tuple[Path, dict]]:
    pairs = []
    for path in sorted(scenarios_dir.glob("*.json")):
        doc = json.loads(path.read_text())
        review = doc.get("review") or {}
        if status and review.get("status") != status:
            continue
        pairs.append((path, doc))
    return pairs


# --------------------------------------------------------------------------- labels
class PairLabels(Labels):
    """The label tools from write_scenarios.py, loaded from a chosen list of files."""

    def __init__(self, files: list[Path]):
        self.text = {}
        self.files = {}
        self.plain = {}
        for f in files:
            self.files[f.name] = f
            if f.suffix.lower() == ".pdf":
                r = subprocess.run(["pdftotext", "-layout", str(f), "-"],
                                   capture_output=True, text=True, timeout=120)
                t = r.stdout if r.returncode == 0 else ""
            else:
                t = f.read_text(errors="ignore")
            lines = []
            for ln in t.splitlines():
                lines.append(re.sub(r"[ \t]+", " ", ln).rstrip())
            self.text[f.name] = lines

    def plain_text(self, name: str) -> str:
        """The label converted WITHOUT -layout (keeps table and column text in reading
        order). Made only when a quote check needs it."""
        if name not in self.plain:
            t = ""
            f = self.files.get(name)
            if f is not None and f.suffix.lower() == ".pdf":
                r = subprocess.run(["pdftotext", str(f), "-"],
                                   capture_output=True, text=True, timeout=120)
                if r.returncode == 0:
                    t = r.stdout
            self.plain[name] = t
        return self.plain[name]

    def full_text(self, name: str) -> str:
        """One label as a single lowercased line, for checking quotes: the -layout text and
        the plain text, both normalized, so a quote matching either one is found."""
        layout = normalize(" ".join(self.text.get(name, [])))
        return layout + " ||| " + normalize(self.plain_text(name))


def download_label(name: str, labels_dir: Path) -> bool:
    """Download one label PDF from EPA PPLS into labels_dir. True if it worked."""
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


def pair_label_files(doc: dict, labels_dir: Path, download: bool) -> tuple[list[Path], list[str]]:
    """Label files for this pair: the ones cited in its evidence, plus any label whose EPA
    number appears in its scenarios. Returns (files found, cited files that are missing)."""
    wanted = []
    for item in doc.get("items") or []:
        for ev in item.get("evidence") or []:
            name = ev.get("label_file", "")
            if name and name not in wanted:
                wanted.append(name)
    found = []
    missing = []
    for name in wanted:
        path = labels_dir / name
        if not path.is_file() and download:
            download_label(name, labels_dir)
        if path.is_file():
            found.append(path)
        else:
            missing.append(name)

    keys = set()
    for item in doc.get("items") or []:
        for number in epa_numbers(str(item.get("scenario", ""))):
            key = bt.epa_key(number)
            if key:
                keys.add(key)
    if labels_dir.is_dir():
        for path in sorted(labels_dir.iterdir()):
            if path.name[:12] in keys and path not in found and path.is_file():
                found.append(path)
    return found, missing


# --------------------------------------------------------------------------- prompt pieces
def pair_quotes(doc: dict) -> list[dict]:
    """Every distinct label quote saved in the pair (both items)."""
    quotes = []
    seen = set()
    for item in doc.get("items") or []:
        for ev in item.get("evidence") or []:
            key = (ev.get("label_file", ""), ev.get("quote", ""))
            if key in seen or not key[1]:
                continue
            seen.add(key)
            quotes.append({"label_file": key[0], "quote": key[1]})
    return quotes


def format_quotes(quotes: list[dict]) -> str:
    lines = []
    for q in quotes:
        lines.append(f"- {q['label_file']}: \"{q['quote']}\"")
    return "\n".join(lines) or "(none)"


FACT_FIELDS = ["pesticide_type", "product_name", "epa_id", "application_site", "application_method",
               "application_rate", "equipment", "weather", "application_time", "target",
               "nearby_sites", "buffer"]


def format_facts(ext: dict | None) -> str:
    """Optional context block from the case extraction (only with --with-extractions)."""
    if ext is None:
        return ""
    lines = ["", "## Facts extracted from the case record (context only)", ""]
    for field in FACT_FIELDS:
        value = ext.get(field)
        if value in (None, "", [], "not_mentioned"):
            continue
        lines.append(f"- {field}: {value}")
    lines.append("")
    return "\n".join(lines)


def build_prompt(item: dict, quotes: list[dict], ext: dict | None, labels: PairLabels, n: int,
                 allow_underspecified: bool) -> str:
    rule = ""
    if allow_underspecified:
        rule = ('\n   "underspecified" if the edit removes a fact a label requirement needs, so '
                "the verdict cannot be decided.")
    edit_types = EDIT_TYPES if allow_underspecified else ["alter", "add"]
    return INSTRUCTION.format(
        item_id=item["id"], verdict=item["verdict"], scenario=item["scenario"],
        quotes=format_quotes(quotes), facts=format_facts(ext), label_list=labels.list(),
        n=n, edit_types=", ".join(edit_types), underspecified_rule=rule)


# --------------------------------------------------------------------------- diff and checks
def words(text: str) -> list[str]:
    return re.findall(r"\S+", text)


def word_diff(before: str, after: str) -> dict:
    """Removed and added word spans between two texts, and how many words changed."""
    a = words(before)
    b = words(after)
    removed = []
    added = []
    changed = 0
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            continue
        if i2 > i1:
            removed.append(" ".join(a[i1:i2]))
        if j2 > j1:
            added.append(" ".join(b[j1:j2]))
        changed = changed + max(i2 - i1, j2 - j1)
    return {"removed": removed, "added": added, "changed_words": changed}


# Characters that differ between a PDF's text and a copied quote but carry no meaning.
DROP_CHARS = ["\u00ad", "\u00ae", "\u2122", "\u00a9", "\u2022", "\u00b7", "\u25aa", "\u25cf",
              "\u200b", "\ufeff"]
SAME_CHARS = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-",
              "\u2014": "-", "\u2010": "-", "\u2011": "-", "\u00a0": " "}


def normalize(text: str) -> str:
    """Lowercase, one space between words, ligatures split (NFKC), and the characters
    above dropped or made plain, so formatting alone never makes a quote fail."""
    text = unicodedata.normalize("NFKC", str(text))
    for ch in DROP_CHARS:
        text = text.replace(ch, "")
    for ch, plain in SAME_CHARS.items():
        text = text.replace(ch, plain)
    return re.sub(r"\s+", " ", text).strip().lower()


def epa_numbers(text: str) -> set[str]:
    found = set()
    for m in re.findall(r"\b\d{1,6}-\d{1,5}(?:-\d{1,6})?\b", text):
        found.add(m)
    return found


def run_checks(original: dict, cf: dict, labels: PairLabels, diff: dict, case_id: str,
               names: list[str], allowed_verdicts: list[str]) -> dict:
    """names: people, businesses and town/county words from the record that must not appear."""
    checks = {}
    checks["has_scenario"] = bool(str(cf.get("scenario", "")).strip())
    checks["verdict_valid"] = cf.get("verdict") in allowed_verdicts
    checks["variable_named"] = bool(str(cf.get("variable", "")).strip())
    checks["edit_type_valid"] = cf.get("edit_type") in EDIT_TYPES
    checks["scenario_changed"] = diff["changed_words"] > 0
    checks["small_change"] = diff["changed_words"] <= MAX_CHANGED_WORDS

    # Every quote must be found in the label it names (spacing and case aside).
    evidence = cf.get("evidence") or []
    quotes_ok = len(evidence) > 0
    for ev in evidence:
        label_text = labels.full_text(os.path.basename(str(ev.get("label_file", ""))))
        quote = normalize(ev.get("quote", ""))
        if not quote or quote not in label_text:
            quotes_ok = False
    checks["quotes_in_labels"] = quotes_ok

    # No new EPA numbers, no case number, no names from the record.
    new_text = str(cf.get("scenario", ""))
    new_epa = epa_numbers(new_text) - epa_numbers(original["scenario"])
    checks["no_new_epa_numbers"] = len(new_epa) == 0
    checks["no_case_number"] = case_id.lower() not in new_text.lower()
    # A name counts only if it is NEW: a word already in the reviewed original scenario
    # (e.g. "Applicator", part of a business name in the record) is not a leak.
    old_text = str(original.get("scenario", ""))
    names_ok = True
    for name in names:
        pattern = r"\b" + re.escape(name) + r"\b"
        if re.search(pattern, new_text, re.I) and not re.search(pattern, old_text, re.I):
            names_ok = False
    checks["no_names"] = names_ok
    return checks


# --------------------------------------------------------------------------- one item
def make_record(source_file: str, original: dict, cf: dict, number: int, labels: PairLabels,
                case_id: str, names: list[str], allowed_verdicts: list[str]) -> dict:
    cf_id = f"{original['id']}-cf{number:02d}"
    diff = word_diff(original["scenario"], str(cf.get("scenario", "")))
    checks = run_checks(original, cf, labels, diff, case_id, names, allowed_verdicts)
    all_passed = True
    for ok in checks.values():
        if not ok:
            all_passed = False
    return {
        "cf_id": cf_id,
        "source_file": source_file,
        "source_item": original["id"],
        "original": {
            "id": original["id"],
            "scenario": original["scenario"],
            "verdict": original["verdict"],
            "evidence": original.get("evidence", []),
        },
        "counterfactual": {
            "id": cf_id,
            "scenario": cf.get("scenario", ""),
            "verdict": cf.get("verdict", ""),
            "evidence": cf.get("evidence", []),
        },
        "diff": {"removed": diff["removed"], "added": diff["added"],
                 "changed_words": diff["changed_words"]},
        "variable": cf.get("variable", ""),
        "edit_type": cf.get("edit_type", ""),
        "change": cf.get("change", ""),
        "why": cf.get("why", ""),
        "label_changed": cf.get("verdict") != original["verdict"],
        "label_reason": cf.get("label_reason", ""),
        "checks": checks,
        "checks_passed": all_passed,
        "review": {"status": "pending", "reviewer": "", "notes": ""},
    }


def item_text_lower(doc: dict) -> str:
    """All scenario text of a pair, lowercased (a word already in an approved item is allowed)."""
    texts = []
    for item in doc.get("items") or []:
        texts.append(str(item.get("scenario", "")))
    return " ".join(texts).lower()


def has_output(out_dir: Path, item_id: str) -> bool:
    """True if out_dir already has a counterfactual file for this item."""
    for path in out_dir.glob(f"{item_id}-cf*.json"):
        if path.is_file():
            return True
    return False


def can_write(path: Path) -> bool:
    """Never overwrite a file a reviewer has touched."""
    if not path.exists():
        return True
    try:
        status = json.loads(path.read_text()).get("review", {}).get("status", "pending")
    except Exception:
        return False
    return status == "pending"


def ask_model(model: str, prompt: str, labels: PairLabels, max_steps: int) -> list[dict]:
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
    usage = {}
    output = agent_loop(model, messages, labels, max_steps, usage)
    return output.get("counterfactuals") or []


def recheck(args) -> int:
    """Re-run the checks on existing counterfactual files. No model calls. Only the
    "checks" and "checks_passed" fields change, and only in files still "pending"."""
    allowed_verdicts = [POSSIBLE_VIOLATION, PROCEED]
    if args.allow_underspecified:
        allowed_verdicts.append(UNDERSPECIFIED)
    label_cache = {}
    updated = 0
    kept_reviewed = 0
    still_failing = []
    for path in sorted(args.out_dir.glob("*.json")):
        rec = json.loads(path.read_text())
        if (rec.get("review") or {}).get("status", "pending") != "pending":
            kept_reviewed = kept_reviewed + 1
            continue
        pair_file = ROOT / rec["source_file"]
        doc = json.loads(pair_file.read_text())
        case_id = str(doc.get("source_case") or doc.get("pair_id"))
        if case_id not in label_cache:
            files, missing = pair_label_files(doc, args.labels_dir, False)
            label_cache[case_id] = PairLabels(files)
        labels = label_cache[case_id]
        names = []
        record_file = ROOT / "data" / "cases" / f"{case_id}.txt"
        if record_file.is_file():
            names = bt.forbidden_names(record_file.read_text(errors="ignore"))
        cf = dict(rec["counterfactual"])
        cf["variable"] = rec.get("variable", "")
        cf["edit_type"] = rec.get("edit_type", "")
        diff = word_diff(rec["original"]["scenario"], str(cf.get("scenario", "")))
        checks = run_checks(rec["original"], cf, labels, diff, case_id, names, allowed_verdicts)
        passed = True
        for ok in checks.values():
            if not ok:
                passed = False
        rec["checks"] = checks
        rec["checks_passed"] = passed
        path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
        updated = updated + 1
        if not passed:
            failed = []
            for k, ok in checks.items():
                if not ok:
                    failed.append(k)
            still_failing.append(f"{rec['cf_id']}: {', '.join(failed)}")
    print(f"rechecked {updated} files in {args.out_dir} ({kept_reviewed} already reviewed, left alone)")
    print(f"{updated - len(still_failing)} pass, {len(still_failing)} fail:")
    for line in still_failing:
        print("  " + line)
    return 0


# --------------------------------------------------------------------------- CLI
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenarios", type=Path, default=ROOT / "scenarios")
    ap.add_argument("--status", default="approved", help="only pair files with this review status")
    ap.add_argument("--labels-dir", type=Path, default=ROOT / "pesticide-labels")
    ap.add_argument("--out-dir", type=Path, default=ROOT / "counterfactuals")
    ap.add_argument("--ids", nargs="*", help="only these pair ids, e.g. PS22-0139")
    ap.add_argument("--limit", type=int, default=0, help="at most this many pairs")
    ap.add_argument("--per-item", type=int, default=2, help="counterfactuals asked per item")
    ap.add_argument("--max-steps", type=int, default=40, help="model calls per item")
    ap.add_argument("--model", help="default: LLM_MODEL without the litellm_proxy/ prefix")
    ap.add_argument("--with-extractions", action="store_true",
                    help="also show the case's facts from data/extractions_opus.jsonl as context")
    ap.add_argument("--allow-underspecified", action="store_true",
                    help="also allow removing a deciding fact, with the verdict 'underspecified'")
    ap.add_argument("--parallel", type=int, default=1,
                    help="how many items to run at the same time (labels still download one by one)")
    ap.add_argument("--skip-existing", action="store_true",
                    help="skip items that already have a file in --out-dir (to continue a stopped run)")
    ap.add_argument("--recheck", action="store_true",
                    help="re-run the checks on the files already in --out-dir (no model calls); "
                         "only files still 'pending' are updated")
    ap.add_argument("--no-download", action="store_true",
                    help="do not download missing labels; skip those pairs instead")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the prompt for the first item and stop (no model calls and no "
                         "counterfactual files; missing labels are still downloaded)")
    ap.add_argument("--env-file", type=Path, default=ROOT / ".env")
    args = ap.parse_args()

    allowed_verdicts = [POSSIBLE_VIOLATION, PROCEED]
    if args.allow_underspecified:
        allowed_verdicts.append(UNDERSPECIFIED)

    if args.recheck:
        return recheck(args)

    extractions = {}
    if args.with_extractions:
        extractions = load_extractions()
    pairs = load_pairs(args.scenarios, args.status)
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
    skipped = 0
    already_done = 0

    # Step 1, one pair at a time: get the labels (downloads happen here, one by one) and
    # build one job per item.
    jobs = []
    for path, doc in pairs:
        case_id = str(doc.get("source_case") or doc.get("pair_id"))
        files, missing = pair_label_files(doc, args.labels_dir, not args.no_download)
        if missing or not files:
            skipped = skipped + 1
            print(f"  {case_id}: skipped, label files not in {args.labels_dir}: "
                  f"{', '.join(missing) or 'none found'}")
            continue
        labels = PairLabels(files)
        ext = None
        if args.with_extractions:
            ext = extractions.get(case_id.upper(), {})
        quotes = pair_quotes(doc)

        record_file = ROOT / "data" / "cases" / f"{case_id}.txt"
        names = []
        if record_file.is_file():
            names = bt.forbidden_names(record_file.read_text(errors="ignore"))
        if ext:
            for place in bt.forbidden_places(ext):
                if place.lower() not in item_text_lower(doc):
                    names.append(place)
        source_file = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)

        for item in doc.get("items") or []:
            if args.skip_existing and has_output(args.out_dir, item["id"]):
                already_done = already_done + 1
                continue
            prompt = build_prompt(item, quotes, ext, labels, args.per_item,
                                  args.allow_underspecified)
            if args.dry_run:
                print("=" * 70)
                print(SYSTEM)
                print("-" * 70)
                print(prompt)
                return 0
            jobs.append({"item": item, "prompt": prompt, "labels": labels, "case_id": case_id,
                         "names": names, "source_file": source_file})

    print(f"{len(jobs)} items to run, {args.parallel} at a time"
          + (f" ({already_done} items already have files, skipped)" if already_done else ""))

    # Step 2: run the items, several at once.
    counts = {"written": 0, "kept_reviewed": 0, "failed_checks": 0, "errors": 0}
    lock = threading.Lock()

    def run_job(job: dict) -> None:
        item = job["item"]
        try:
            cfs = ask_model(model, job["prompt"], job["labels"], args.max_steps)
        except Exception as e:
            with lock:
                counts["errors"] = counts["errors"] + 1
                print(f"  {item['id']}: model error: {e}", flush=True)
            return
        number = 0
        for cf in cfs:
            number = number + 1
            rec = make_record(job["source_file"], item, cf, number, job["labels"], job["case_id"],
                              job["names"], allowed_verdicts)
            out = args.out_dir / f"{rec['cf_id']}.json"
            with lock:
                if not can_write(out):
                    counts["kept_reviewed"] = counts["kept_reviewed"] + 1
                    continue
                out.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
                counts["written"] = counts["written"] + 1
                if not rec["checks_passed"]:
                    counts["failed_checks"] = counts["failed_checks"] + 1
                flag = "" if rec["checks_passed"] else "  (failed checks)"
                print(f"  {rec['cf_id']}: {rec['variable']} {rec['edit_type']}, "
                      f"label_changed={rec['label_changed']}{flag}", flush=True)

    with cf_pool.ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        futures = []
        for job in jobs:
            futures.append(pool.submit(run_job, job))
        for f in futures:
            f.result()

    written = counts["written"]
    kept_reviewed = counts["kept_reviewed"]
    failed_checks = counts["failed_checks"]
    errors = counts["errors"]
    print(f"wrote {written} files to {args.out_dir} "
          f"({failed_checks} failed checks, {kept_reviewed} already reviewed and left alone, "
          f"{skipped} pairs skipped for missing labels, {errors} model errors)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
