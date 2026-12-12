"""Scenario stage without containers: a model writes each case's item pair on the host,
using tools to search the label text, then the task's own verifier (hard checks + rubric
judge) scores it, --samples times (the judge is stochastic): an item passes when at
least --pass-votes of the samples pass it. Items that fail are revised with feedback from
a failing sample, for up to --revisions rounds; the round with the most passing items
(then the highest mean reward) is kept.

Reads the tasks built by `build_tasks.py scenario` (datasets/scenario/<id>/): the
instruction (guidelines, rubric, target verdicts), the record, the extraction, the labels
and tests/ (verifier, spec). Writes a Harbor-like job directory, so collect.py and
summarize.py work unchanged:

  jobs/<job>/<id>__final/artifacts/app/output/scenario.json   best attempt
  jobs/<job>/<id>__final/verifier/{details.json,reward.txt}
  jobs/<job>/<id>__final/agent/{transcript.json,attempts.json}

Usage:
  python scripts/write_scenarios.py [--tasks datasets/scenario] [--ids ps24-0270 ...]
         [--job-name NAME] [-n 6] [--revisions 2] [--samples 4] [--pass-votes 3]
         [--model MODEL]

Credentials and model come from .env (LLM_BASE_URL, LLM_API_KEY, LLM_MODEL); the judge
uses JUDGE_* / LLM_* as in tasks/scenario/task.toml (default judge gpt-5.5).
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_TOOL_CHARS = 12_000

TOOLS = [
    {"type": "function", "function": {
        "name": "list_labels",
        "description": "List the label files for this case with their line counts and first lines.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "search_label",
        "description": ("Search one label's text (pdftotext -layout) with a case-insensitive "
                        "regular expression. Returns matching lines with line numbers and context."),
        "parameters": {"type": "object", "properties": {
            "file": {"type": "string", "description": "label file name"},
            "pattern": {"type": "string", "description": "regular expression, e.g. 'wind|drift'"},
            "context": {"type": "integer", "description": "lines of context (default 3)"}},
            "required": ["file", "pattern"]}}},
    {"type": "function", "function": {
        "name": "read_label",
        "description": "Read lines of one label's text, starting at a line number (max 200 lines).",
        "parameters": {"type": "object", "properties": {
            "file": {"type": "string"},
            "start_line": {"type": "integer"},
            "num_lines": {"type": "integer"}},
            "required": ["file", "start_line"]}}},
    {"type": "function", "function": {
        "name": "submit",
        "description": ("Submit the final output: the JSON object described under Output "
                        "({\"items\": [...]} or {\"skip_reason\": ...})."),
        "parameters": {"type": "object", "properties": {
            "output": {"type": "object", "description": "the scenario.json object"}},
            "required": ["output"]}}},
]

SYSTEM = """You write benchmark items from pesticide enforcement case records. You cannot run
commands. The case record and the extracted facts are in the message. Read the labels
with the tools list_labels, search_label and read_label; quote label text exactly as the
tools show it. When you are done, call submit with the output JSON object. Where the
task text below says to run pdftotext or to write /app/output/scenario.json, use the
label tools and submit instead."""


# --------------------------------------------------------------------------- env / LLM
def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$", line)
        if m and m.group(1) not in os.environ:
            os.environ[m.group(1)] = m.group(2).strip().strip("'\"")


def chat(model: str, messages: list, tools: list | None, retries: int = 4) -> dict:
    base = (os.environ.get("LLM_BASE_URL") or "").rstrip("/")
    base = base if base.endswith("/v1") else base + "/v1"
    body = {"model": model, "messages": messages,
            "max_tokens": int(os.environ.get("LLM_MAX_TOKENS", "16000"))}
    if tools:
        body["tools"] = tools
    data = json.dumps(body).encode()
    last = ""
    for attempt in range(retries):
        req = urllib.request.Request(base + "/chat/completions", data=data, method="POST", headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + os.environ.get("LLM_API_KEY", "")})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read()[:500].decode(errors='ignore')}"
            if e.code < 500 and e.code != 429:
                break  # e.g. a content-filter block: deterministic
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
        time.sleep(10 * (attempt + 1))
    raise RuntimeError(last or "request failed")


# --------------------------------------------------------------------------- labels
class Labels:
    def __init__(self, labels_dir: Path):
        self.text: dict[str, list[str]] = {}
        for f in sorted(labels_dir.glob("*")):
            if f.name.startswith(".") or not f.is_file():
                continue
            if f.suffix.lower() == ".pdf":
                r = subprocess.run(["pdftotext", "-layout", str(f), "-"],
                                   capture_output=True, text=True, timeout=120)
                t = r.stdout if r.returncode == 0 else ""
            else:
                t = f.read_text(errors="ignore")
            self.text[f.name] = [re.sub(r"[ \t]+", " ", ln).rstrip() for ln in t.splitlines()]

    def _get(self, name: str) -> list[str] | None:
        return self.text.get(os.path.basename(str(name)))

    def list(self) -> str:
        if not self.text:
            return "(no labels for this case)"
        out = []
        for name, lines in self.text.items():
            head = " | ".join(ln.strip() for ln in lines[:40] if ln.strip())[:200]
            out.append(f"{name}: {len(lines)} lines. Starts: {head}")
        return "\n".join(out)

    def search(self, name: str, pattern: str, context: int = 3) -> str:
        lines = self._get(name)
        if lines is None:
            return f"no such label {name!r}; files: {', '.join(self.text) or 'none'}"
        try:
            rx = re.compile(pattern, re.I)
        except re.error as e:
            return f"bad regular expression: {e}"
        context = max(0, min(int(context or 3), 15))
        hits = [i for i, ln in enumerate(lines) if rx.search(ln)]
        if not hits:
            return "no matches"
        out, shown, prev = [], set(), -2
        for i in hits:
            for j in range(max(0, i - context), min(len(lines), i + context + 1)):
                if j in shown:
                    continue
                if j != prev + 1:
                    out.append("--")
                out.append(f"{j + 1}: {lines[j]}")
                shown.add(j)
                prev = j
        text = "\n".join(out)
        if len(text) > MAX_TOOL_CHARS:
            text = text[:MAX_TOOL_CHARS] + f"\n[... {len(hits)} matching lines in total; narrow the pattern]"
        return text

    def read(self, name: str, start: int, n: int = 120) -> str:
        lines = self._get(name)
        if lines is None:
            return f"no such label {name!r}; files: {', '.join(self.text) or 'none'}"
        start = max(1, int(start or 1))
        n = max(1, min(int(n or 120), 200))
        chunk = [f"{j + 1}: {lines[j]}" for j in range(start - 1, min(len(lines), start - 1 + n))]
        return "\n".join(chunk)[:MAX_TOOL_CHARS] or "(past the end of the label)"


# --------------------------------------------------------------------------- one case
def run_tool(labels: Labels, name: str, args: dict) -> str:
    if name == "list_labels":
        return labels.list()
    if name == "search_label":
        return labels.search(args.get("file", ""), args.get("pattern", ""), args.get("context", 3))
    if name == "read_label":
        return labels.read(args.get("file", ""), args.get("start_line", 1), args.get("num_lines", 120))
    return f"unknown tool {name!r}"


def agent_loop(model: str, messages: list, labels: Labels, max_steps: int, usage: dict) -> dict:
    """Run until the model calls submit; returns the submitted output object."""
    for _ in range(max_steps):
        r = chat(model, messages, TOOLS)
        for k, v in (r.get("usage") or {}).items():
            if isinstance(v, int):
                usage[k] = usage.get(k, 0) + v
        choice = r["choices"][0]
        msg = choice.get("message") or {}
        calls = msg.get("tool_calls") or []
        messages.append({"role": "assistant", "content": msg.get("content") or "",
                         **({"tool_calls": calls} if calls else {})})
        if not calls:
            if choice.get("finish_reason") == "content_filter":
                raise RuntimeError("blocked by the model endpoint's content filter")
            messages.append({"role": "user", "content":
                             "Use the label tools if you need to, then call submit with the output JSON."})
            continue
        submitted = None
        for c in calls:
            fn = c.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError as e:
                args, err = {}, f"arguments are not valid JSON: {e}"
            else:
                err = ""
            if fn.get("name") == "submit" and not err:
                out = args.get("output", args)
                if isinstance(out, str):
                    try:
                        out = json.loads(out)
                    except json.JSONDecodeError as e:
                        err = f"output is not valid JSON: {e}"
                if not err and not isinstance(out, dict):
                    err = "output must be a JSON object"
                if not err:
                    submitted = out
                    result = "submitted"
                else:
                    result = err
            else:
                result = err or run_tool(labels, fn.get("name", ""), args)
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": result})
        if submitted is not None:
            return submitted
    raise RuntimeError(f"no submit after {max_steps} steps")


def verify(task: Path, output: dict, workdir: Path) -> dict:
    """Run the task's verifier on `output`; returns details (with "reward")."""
    workdir.mkdir(parents=True, exist_ok=True)
    out = workdir / "scenario.json"
    out.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n")
    t = task / "tests"
    cmd = [sys.executable, str(t / "verify.py"), "--output", str(out),
           "--spec", str(t / "spec.json"),
           "--labels-dir", str(task / "environment" / "pesticide-labels"),
           "--record", str(t / "record.txt"), "--extraction", str(t / "extraction.json"),
           "--rubric", str(t / "rubric.md"), "--guidelines", str(t / "guidelines.md"),
           "--details", str(workdir / "details.json"), "--reward", str(workdir / "reward.txt")]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if r.returncode != 0 or not (workdir / "details.json").is_file():
        return {"error": f"verifier failed: {r.stderr[-1000:]}", "reward": 0.0}
    return json.loads((workdir / "details.json").read_text())


def verify_samples(task: Path, output: dict, workdir: Path, samples: int, votes: int) -> dict:
    """Verify `samples` times (in parallel) and combine: an item passes with >= `votes`
    passing samples; its score and the reward are means over the samples. Each item's
    details (checks, judge reasons) come from a failing sample when it failed, so
    feedback() can use them. Per-sample details stay in workdir/s<i>/."""
    if samples <= 1:
        d = verify(task, output, workdir)
        for r in (d.get("items") or {}).values():
            if "skip_reason" not in r:
                r["pass_votes"] = f"{int(bool(r.get('passed')))}/1"
        return d
    with cf.ThreadPoolExecutor(samples) as pool:
        ds = list(pool.map(lambda i: verify(task, output, workdir / f"s{i}"), range(samples)))
    ok = [d for d in ds if "error" not in d or d.get("items") or d.get("skip_reason")]
    if not ok:
        return ds[0]
    out = json.loads(json.dumps(ok[0]))
    out["samples"] = len(ok)
    out["sample_rewards"] = [d.get("reward", 0.0) for d in ok]
    out["reward"] = sum(out["sample_rewards"]) / len(ok)
    for v, r in (out.get("items") or {}).items():
        if "skip_reason" in r:
            continue
        rs = [d["items"][v] for d in ok if v in (d.get("items") or {})]
        n = sum(bool(x.get("passed")) for x in rs)
        passed = n >= min(votes, len(rs))
        fail = next((x for x in rs if not x.get("passed")), None)
        r = json.loads(json.dumps(fail)) if (not passed and fail) else r
        r["passed"] = passed
        r["pass_votes"] = f"{n}/{len(rs)}"
        r["score"] = sum(float(x.get("score", 0.0)) for x in rs) / len(rs)
        crit = {}
        for x in rs:
            for c, sc in (x.get("rubric") or {}).items():
                crit.setdefault(c, []).append(sc)
        if crit:
            r["rubric_mean"] = {c: sum(v_) / len(v_) for c, v_ in crit.items()}
        out["items"][v] = r
    out["passed"] = any(r.get("passed") for r in out["items"].values())
    return out


def n_passed(details: dict) -> int:
    return sum(bool(r.get("passed")) for r in (details.get("items") or {}).values())


def feedback(details: dict) -> str | None:
    """Revision request from the verifier details, or None if every item passed."""
    if details.get("skip_reason"):
        return None
    parts = []
    for variant, res in (details.get("items") or {}).items():
        if res.get("passed") or res.get("skip_reason"):
            continue
        lines = [f"## The {variant} item did not pass"]
        failed = [k for k, ok in (res.get("checks") or {}).items() if not ok]
        if failed:
            lines.append("Automatic checks failed: " + ", ".join(failed))
            for k in ("outcome_terms_found", "dates_found", "road_numbers_found",
                      "names_found", "places_found", "unknown_epa_ids"):
                if res.get(k):
                    lines.append(f"  {k}: {res[k]}")
        for ev in res.get("evidence") or []:
            if not ev.get("grounded"):
                lines.append(f"Quote not found verbatim in {ev.get('label_file')}.")
        j = res.get("judge") or {}
        for c, s in (j.get("scores") or {}).items():
            if s.get("score", 2) < 2:
                lines.append(f"- {c}: {s['score']}/2 - {s.get('reason', '')}")
        if j.get("suggested_fix"):
            lines.append("Suggested fix: " + str(j["suggested_fix"]))
        if j.get("error"):
            lines.append("(The reviewer could not grade this item: " + str(j["error"])[:200] + ")")
        parts.append("\n".join(lines))
    if not parts:
        return None
    return ("A reviewer checked your submission against the record, the labels and the rubric.\n\n"
            + "\n\n".join(parts)
            + "\n\nRevise and submit the complete output again (both items). Keep what passed "
              "unless the fix requires changing it; if the twin must change, keep it a minimal "
              "change of the case item. If an item cannot be fixed, give it a skip_reason.")


def run_case(task: Path, job: Path, model: str, revisions: int, max_steps: int,
             samples: int = 1, votes: int = 1) -> dict:
    case = task.name
    trial = job / f"{case}__final"
    started = datetime.now().isoformat()
    env = task / "environment" / "case"
    instruction = (task / "instruction.md").read_text()
    record = (env / "record.txt").read_text(errors="ignore")
    extraction = (env / "extraction.json").read_text(errors="ignore")
    labels = Labels(task / "environment" / "pesticide-labels")
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"{instruction}\n\n## Case record\n<record>\n{record}\n</record>\n\n"
                                    f"## Extraction\n<extraction>\n{extraction}\n</extraction>\n\n"
                                    f"## Labels\n{labels.list()}"},
    ]
    usage: dict = {}
    attempts = []
    best = None
    error = ""
    try:
        for rev in range(revisions + 1):
            output = agent_loop(model, messages, labels, max_steps, usage)
            details = verify_samples(task, output, job / ".attempts" / case / f"r{rev}", samples, votes)
            attempts.append({"revision": rev, "reward": details.get("reward", 0.0),
                             "n_passed": n_passed(details), "output": output, "details": details})
            if best is None or (attempts[-1]["n_passed"], attempts[-1]["reward"]) > \
                    (best["n_passed"], best["reward"]):
                best = attempts[-1]
            fb = feedback(details)
            if fb is None or rev == revisions:
                break
            messages.append({"role": "user", "content": fb})
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
        if not isinstance(e, RuntimeError):
            error += "\n" + traceback.format_exc()[-1500:]

    (trial / "agent").mkdir(parents=True, exist_ok=True)
    (trial / "verifier").mkdir(parents=True, exist_ok=True)
    (trial / "agent" / "transcript.json").write_text(json.dumps(messages, indent=1, ensure_ascii=False))
    (trial / "agent" / "attempts.json").write_text(json.dumps(
        [{k: a[k] for k in ("revision", "reward", "n_passed", "output")} for a in attempts], indent=1,
        ensure_ascii=False))
    if best is not None:
        out_dir = trial / "artifacts" / "app" / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "scenario.json").write_text(json.dumps(best["output"], indent=2, ensure_ascii=False) + "\n")
        details = dict(best["details"])
        details["revision"] = best["revision"]
        details["n_attempts"] = len(attempts)
    else:
        details = {"kind": "scenario", "case_id": case, "items": {}, "reward": 0.0,
                   "error": error or "no output"}
    if error:
        details["writer_error"] = error
    details["usage"] = usage
    reward = float(details.get("reward", 0.0))
    (trial / "verifier" / "details.json").write_text(json.dumps(details, indent=2, ensure_ascii=False))
    (trial / "verifier" / "reward.txt").write_text(f"{reward:.4f}\n")
    (trial / "result.json").write_text(json.dumps({
        "task": case, "model": model, "started_at": started,
        "finished_at": datetime.now().isoformat(), "reward": reward,
        "attempt_rewards": [a["reward"] for a in attempts], "error": error, "usage": usage}, indent=2))
    return {"case": case, "reward": reward, "attempts": [a["reward"] for a in attempts], "error": error}


def rejudge_case(task: Path, job: Path, samples: int = 1, votes: int = 1) -> tuple[float, float]:
    """Re-run the verifier on a finished case's final output; keeps the old details as
    verifier/details.prev.json."""
    trial = job / f"{task.name}__final"
    out = trial / "artifacts" / "app" / "output" / "scenario.json"
    vdir = trial / "verifier"
    old = json.loads((vdir / "details.json").read_text())
    if not out.is_file():
        return old.get("reward", 0.0), old.get("reward", 0.0)
    details = verify_samples(task, json.loads(out.read_text()), job / ".rejudge" / task.name, samples, votes)
    for k in ("revision", "n_attempts", "usage", "writer_error"):
        if k in old:
            details[k] = old[k]
    (vdir / "details.prev.json").write_text(json.dumps(old, indent=2, ensure_ascii=False))
    (vdir / "details.json").write_text(json.dumps(details, indent=2, ensure_ascii=False))
    (vdir / "reward.txt").write_text(f"{float(details.get('reward', 0.0)):.4f}\n")
    return old.get("reward", 0.0), float(details.get("reward", 0.0))


# --------------------------------------------------------------------------- CLI
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", type=Path, default=ROOT / "datasets" / "scenario")
    ap.add_argument("--ids", nargs="*", help="only these task ids (e.g. ps24-0270)")
    ap.add_argument("--jobs-dir", type=Path, default=ROOT / "jobs")
    ap.add_argument("--job-name")
    ap.add_argument("--model", help="default: LLM_MODEL without the litellm_proxy/ prefix")
    ap.add_argument("-n", "--concurrency", type=int, default=6)
    ap.add_argument("--revisions", type=int, default=2, help="revision rounds after feedback")
    ap.add_argument("--samples", type=int, default=4, help="judge samples per attempt")
    ap.add_argument("--pass-votes", type=int, default=3,
                    help="passing samples needed for an item to pass")
    ap.add_argument("--max-steps", type=int, default=40, help="model calls per attempt")
    ap.add_argument("--env-file", type=Path, default=ROOT / ".env")
    ap.add_argument("--rejudge", action="store_true",
                    help="re-run the verifier (e.g. with a new judge) on each finished case's "
                         "final output instead of writing; no writer calls")
    args = ap.parse_args()

    load_env(args.env_file)
    model = args.model or os.environ.get("LLM_MODEL", "").removeprefix("litellm_proxy/")
    if not model or not os.environ.get("LLM_BASE_URL"):
        sys.exit("set LLM_MODEL and LLM_BASE_URL (and LLM_API_KEY) in .env or the environment")
    tasks = sorted(p for p in args.tasks.iterdir() if (p / "instruction.md").is_file())
    if args.ids:
        want = {i.lower() for i in args.ids}
        tasks = [t for t in tasks if t.name.lower() in want]
    name = args.job_name or f"scenario-writer-{model.replace('/', '_')}-{datetime.now():%Y%m%d-%H%M%S}"
    job = args.jobs_dir / name
    job.mkdir(parents=True, exist_ok=True)
    def finished(p: Path) -> bool:  # written without an error (errors are retried)
        try:
            return not json.loads((p / "result.json").read_text()).get("error")
        except Exception:
            return False
    done = {p.name.split("__")[0] for p in job.glob("*__final") if finished(p)}
    if args.rejudge:
        targets = [t for t in tasks if t.name in done]
        print(f"job {job}: re-judging {len(targets)} finished cases", flush=True)
        with cf.ThreadPoolExecutor(args.concurrency) as pool:
            futs = {pool.submit(rejudge_case, t, job, args.samples, args.pass_votes): t for t in targets}
            for i, f in enumerate(cf.as_completed(futs), 1):
                try:
                    old_r, new_r = f.result()
                    print(f"[{i}/{len(targets)}] {futs[f].name}: {old_r:.2f} -> {new_r:.2f}", flush=True)
                except Exception as e:
                    print(f"[{i}/{len(targets)}] {futs[f].name}: crashed: {e}", flush=True)
        subprocess.run([sys.executable, str(ROOT / "scripts" / "summarize.py"), str(job),
                        "--csv", str(job / "results.csv")])
        return 0
    todo = [t for t in tasks if t.name not in done]
    print(f"job {job}: {len(todo)} cases to write ({len(done)} already done), model {model}", flush=True)

    with cf.ThreadPoolExecutor(args.concurrency) as pool:
        futs = {pool.submit(run_case, t, job, model, args.revisions, args.max_steps,
                            args.samples, args.pass_votes): t for t in todo}
        for i, f in enumerate(cf.as_completed(futs), 1):
            try:
                r = f.result()
                print(f"[{i}/{len(todo)}] {r['case']}: reward {r['reward']:.2f} "
                      f"attempts {r['attempts']}" + (f"  ERROR {r['error'][:150]}" if r['error'] else ""),
                      flush=True)
            except Exception as e:
                print(f"[{i}/{len(todo)}] {futs[f].name}: crashed: {e}", flush=True)
    subprocess.run([sys.executable, str(ROOT / "scripts" / "summarize.py"), str(job),
                    "--csv", str(job / "results.csv")])
    subprocess.run([sys.executable, str(ROOT / "scripts" / "collect.py"), str(job),
                    "--kind", "scenario"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
