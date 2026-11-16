"""LLM rubric judge for a generated scenario (called from verify.py).

The judge sees the case record, the extraction seed, the text of the case's labels,
the rubric (tests/rubric.md) and the agent's scenario.json, and returns a 0/1/2 score
with a reason for each rubric criterion.

Configuration (environment, set through [verifier.env] in task.toml):
  JUDGE            "off" to skip (default on)
  JUDGE_MODEL      model name on the endpoint (default us.anthropic.claude-sonnet-5)
  JUDGE_FALLBACK_MODEL  used if JUDGE_MODEL fails or its content filter blocks the
                   reply (default gpt-5.5; "none" to disable)
  JUDGE_BASE_URL   OpenAI-compatible base URL (falls back to LLM_BASE_URL)
  JUDGE_API_KEY    API key (falls back to LLM_API_KEY)

Only the standard library is used, so the task image needs no extra packages.
"""

from __future__ import annotations

import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request

CRITERIA = ["faithful", "complete", "neutral", "derivable", "evidence", "anonymous"]
TWIN_CRITERIA = CRITERIA + ["minimal_change"]
MAX_RECORD_CHARS = 80_000
MAX_LABEL_CHARS = 400_000  # all labels together (~100k tokens); larger sets are excerpted
# Lines worth keeping when a label must be excerpted: binding wording and drift/site terms.
BINDING = re.compile(
    r"\b(do not|don't|must|shall|prohibit\w*|maximum|max\.|not (?:to )?exceed|only (?:when|if|apply|be)|"
    r"restrict\w*|setback|buffer|wind|drift|inversion|sensitive|downwind|re-?entry|pre-?harvest|"
    r"interval|not for use|not registered|is a violation)\b", re.I)

SYSTEM = """You review benchmark items for a pesticide label-compliance benchmark.
Items are written in pairs from an Office of Indiana State Chemist case record: a "case"
item recasting the case as a person's question about a planned application, and a
"twin" that changes only the decisive fact(s) to flip the answer. A model will later
read only one item, look up the product labels, and answer `possible_violation` or
`proceed`. You grade ONE item against the rubric below. Be strict: you are the last check before a human reviewer, and errors of
fact or missing decisive facts make the item useless.

The writer followed these guidelines; use them to decide what the scenario should and
should not contain.

<guidelines>
{guidelines}
</guidelines>

{rubric}

Answer with one JSON object and nothing else:
{{
  "decisive_facts": ["the fact(s) in the record that decide the target verdict"],
  "scores": {{
{score_lines}
  }},
  "suggested_fix": "what to change so every criterion scores 2 (empty if none)"
}}
Reasons should be one or two sentences and quote the scenario or record where useful."""

USER = """## Item to grade: the {variant} item, target verdict `{target}`

## Case record
<record>
{record}
</record>

## Extraction (seed facts given to the writer; may be incomplete or wrong)
<extraction>
{extraction}
</extraction>

## Labels available to the writer (text extracted from PDF; whitespace collapsed)
{labels}

{other_block}## Item to grade (the writer's output)
<output>
{output}
</output>"""


def _config() -> dict | None:
    if os.environ.get("JUDGE", "on").strip().lower() in ("off", "0", "false", "no"):
        return None
    return {
        "model": os.environ.get("JUDGE_MODEL") or "us.anthropic.claude-sonnet-5",
        "fallback": os.environ.get("JUDGE_FALLBACK_MODEL") or "gpt-5.5",
        "base_url": (os.environ.get("JUDGE_BASE_URL") or os.environ.get("LLM_BASE_URL") or "").rstrip("/"),
        "api_key": os.environ.get("JUDGE_API_KEY") or os.environ.get("LLM_API_KEY") or "",
    }


def _chat(cfg: dict, system: str, user: str, retries: int = 3) -> str:
    """Call the judge model; on failure (incl. a content-filter block) try the fallback."""
    try:
        return _chat_one(cfg, cfg["model"], system, user, retries)
    except Exception as e:
        fb = cfg.get("fallback")
        if not fb or fb.lower() == "none" or fb == cfg["model"]:
            raise
        cfg["used_fallback"] = f"{fb} (primary: {e})"
        return _chat_one(cfg, fb, system, user, retries)


def _chat_one(cfg: dict, model: str, system: str, user: str, retries: int) -> str:
    url = cfg["base_url"]
    url = url if url.endswith("/v1") else url + "/v1"
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0,
        "max_tokens": 16000,
        "response_format": {"type": "json_object"},
    }
    body = json.dumps(payload).encode()
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(
            url + "/chat/completions", data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {cfg['api_key']}"})
        try:
            with urllib.request.urlopen(req, timeout=240) as r:
                choice = json.load(r)["choices"][0]
            content = (choice.get("message") or {}).get("content") or ""
            if content.strip():
                return content
            last = f"empty reply (finish_reason={choice.get('finish_reason')!r})"
            if choice.get("finish_reason") in ("content_filter", "length"):
                break  # deterministic; go to the fallback model
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read()[:300].decode(errors='ignore')}"
            if e.code == 400 and "response_format" in payload:
                # endpoint does not support JSON mode; fall back to plain text
                payload.pop("response_format")
                body = json.dumps(payload).encode()
                continue
            if e.code < 500 and e.code != 429:
                break
        except Exception as e:  # network errors, timeouts, bad JSON
            last = f"{type(e).__name__}: {e}"
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(last or "judge request failed")


def _parse(text: str, criteria: list[str]) -> dict:
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    data = json.loads(raw)
    scores = {}
    for c in criteria:
        item = (data.get("scores") or {}).get(c) or {}
        s = item.get("score")
        if not isinstance(s, (int, float)) or s not in (0, 1, 2):
            raise ValueError(f"missing or invalid score for {c!r}")
        scores[c] = {"score": int(s), "reason": str(item.get("reason", ""))}
    data["scores"] = scores
    return data


def _alnum(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKC", s).lower())


def excerpt(text: str, quotes: list[str], budget: int, context: int = 2) -> str:
    """Up to `budget` characters of a label: first the lines inside the item's quotes,
    then lines with binding wording (BINDING), each with `context` lines around it."""
    lines = text.splitlines()
    qs = [_alnum(q) for q in quotes if len(_alnum(q)) >= 20]
    quote_lines = [i for i, ln in enumerate(lines)
                   if len(_alnum(ln)) >= 15 and any(_alnum(ln) in q for q in qs)]
    binding_lines = [i for i, ln in enumerate(lines) if BINDING.search(ln)]
    keep: set[int] = set()
    used = 0
    for i in quote_lines + binding_lines:
        new = [j for j in range(max(0, i - context), min(len(lines), i + context + 1))
               if j not in keep]
        cost = sum(len(lines[j]) + 1 for j in new)
        if used + cost > budget:
            if i in quote_lines:
                continue
            break
        keep.update(new)
        used += cost
    out, prev = [], -2
    for j in sorted(keep):
        if j != prev + 1:
            out.append("[...]")
        out.append(lines[j])
        prev = j
    return "\n".join(out)


def judge(*, output: dict, target: str, record: str, extraction: str,
          labels: dict[str, str], rubric: str, guidelines: str = "",
          variant: str = "case", other: dict | None = None,
          grounding: list | None = None) -> dict:
    """Return {"scores": {criterion: {score, reason}}, "mean": float in [0,1], ...}
    or {"skipped": reason} / {"error": message}."""
    cfg = _config()
    if cfg is None:
        return {"skipped": "JUDGE=off"}
    if not cfg["base_url"] or not cfg["api_key"]:
        return {"skipped": "no JUDGE_/LLM_ base URL or API key in the verifier environment"}

    squeeze = re.compile(r"[ \t]+")
    texts = {name: squeeze.sub(" ", t) for name, t in labels.items()}
    total = sum(len(t) for t in texts.values())
    budget = None if total <= MAX_LABEL_CHARS else MAX_LABEL_CHARS // max(len(texts), 1)
    quotes: dict[str, list[str]] = {}
    for ev in (output or {}).get("evidence") or []:
        if isinstance(ev, dict):
            quotes.setdefault(os.path.basename(str(ev.get("label_file", ""))), []).append(
                str(ev.get("quote", "")))
    blocks = []
    for name, t in texts.items():
        if budget and len(t) > budget:
            blocks.append('<label file="%s" excerpted="true">\n%s\n</label>'
                          % (name, excerpt(t, quotes.get(name, []), budget)))
        else:
            blocks.append('<label file="%s">\n%s\n</label>' % (name, t))
    label_block = "\n\n".join(blocks) or "(no labels)"
    if budget:
        label_block = ("Some labels are too long to include whole. Labels marked "
                       'excerpted="true" show only the lines in the item\'s quotes and the lines '
                       "with binding or drift-related wording, with [...] for omitted text. Do not "
                       "treat a requirement as absent just because it is not in an excerpt.\n\n"
                       + label_block)
    if grounding:
        label_block += ("\n\nAutomatic check of the item's evidence quotes against the full "
                        "label text (exact match ignoring spacing/punctuation):\n"
                        + "\n".join("- %s: %s" % (g["label_file"], "found" if g["grounded"]
                                                   else "NOT found") for g in grounding))
    criteria = TWIN_CRITERIA if variant == "twin" else CRITERIA
    score_lines = ",\n".join(
        '    "%s": {"score": %s, "reason": "..."}' % (c, "0|2" if c == "anonymous" else "0|1|2")
        for c in criteria)
    other_block = ""
    if variant == "twin":
        other_block = ("## The case item this twin was made from\n<case_item>\n%s\n</case_item>\n\n"
                       % json.dumps(other, indent=2, ensure_ascii=False) if other else
                       "## The case item this twin was made from\n(missing)\n\n")
    user = USER.format(variant=variant, target=target, record=record[:MAX_RECORD_CHARS],
                       extraction=extraction, labels=label_block, other_block=other_block,
                       output=json.dumps(output, indent=2, ensure_ascii=False))
    system = SYSTEM.format(rubric=rubric, guidelines=guidelines or "(none)",
                           score_lines=score_lines)

    data, err, text = None, "", ""
    for _ in range(2):  # one retry if the reply is not valid JSON
        try:
            text = _chat(cfg, system, user)
            data = _parse(text, criteria)
            break
        except Exception as e:
            err = str(e)
    if data is None:
        return {"error": f"judge failed: {err}", "raw": text[:2000],
                "model": cfg.get("used_fallback") or cfg["model"]}
    data["model"] = cfg.get("used_fallback") or cfg["model"]
    data["mean"] = sum(v["score"] for v in data["scores"].values()) / (2 * len(data["scores"]))
    data["min"] = min(v["score"] for v in data["scores"].values())
    return data
