"""Rebuild dashboard/index.html from the repo data. Run from the repo root:
    python3 dashboard/build.py

Reads data/annotations.jsonl, data/extractions_opus.jsonl, scenarios/ and
results/compliance_opus55.jsonl. For cases with no pair, the reason comes from the scenario
writers' outputs under jobs/ (gitignored); where those are not on disk the row says
"No output found".
"""
import collections, datetime, json, pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_tasks as bt  # noqa: E402

EXCL = {"PS24-0138": "Duplicate of PS24-0136", "PS24-0139": "Duplicate of PS24-0136",
        "PS24-0113": "Duplicate of PS24-0103", "PS25-0293": "Label PDF has no readable text",
        "PS22-0173": "Repeats the application in PS22-0172", "PS23-0293": "Repeats the application in PS23-0292",
        "PS25-0149": "Proceed item has a wind under 3 mph, where the label requires an inversion check",
        "PS22-0138": "Proceed item has a wind under 3 mph, where the label requires an inversion check",
        "PS24-0029": "Disposal case; the pair rests on a future plan",
        "PS23-0178": "Proceed item has the wind blowing toward the garden"}


def jsonl(p):
    return [json.loads(l) for l in open(ROOT / p) if l.strip()]


def job_output(cid):
    for r in ["jobs/opus-scenarios-1201", "jobs/opus-retry", "jobs/opus-scenarios", "jobs/opus-scenarios-new",
              "jobs/opus-scenarios-b2", "jobs/opus-scenarios-1130"]:
        f = ROOT / r / cid.lower() / "scenario.json"
        if f.exists():
            return json.load(open(f))


def category(e, t):
    v = str(e.get("verdict", "")).lower()
    if t == "possible_violation": return "Violation from the spraying"
    if t == "proceed": return "No violation, spraying described"
    if v == "documentary_only": return "Paperwork only"
    if v == "no_violation": return "No violation, no spraying details"
    if v in ("cited", "warned"): return "Cited/warned for something else"
    return "Sent to EPA or mixed"


def main():
    pairs = {p.stem.upper(): json.load(open(p)) for p in (ROOT / "scenarios").glob("*.json")}
    s3 = jsonl("results/compliance_opus55.jsonl") if (ROOT / "results/compliance_opus55.jsonl").exists() else []
    s3by = collections.defaultdict(dict)
    for r in s3:
        twin = r["id"].endswith("-twin")
        s3by[r["id"].replace("-twin", "").upper()]["twin" if twin else "case"] = r["correct"]
    cases = []
    for src, exts in [("annotated", jsonl("data/annotations.jsonl")), ("new", jsonl("data/extractions_opus.jsonl"))]:
        for e in exts:
            cid = e["case_id"].upper(); t = bt.scenario_target(e, "applied")
            row = dict(id=cid, year="20" + cid[2:4], source=src, verdict=e.get("verdict"), category=category(e, t),
                       target=t, pesticide_type=str(e.get("pesticide_type", "")).lower() or "not mentioned")
            if cid in pairs and not t:  # a pair exists although the extraction is not a scenario target
                t = row["target"] = pairs[cid]["items"][0].get("verdict")
                row["category"] = category(e, t)
            if t:
                if cid in pairs:
                    row.update(pair="pair",
                               review=pairs[cid].get("review", {}).get("status"),
                               writer="GPT-5.5" if "gpt" in pairs[cid].get("job", "") else "Opus 5.5")
                    if cid in s3by:
                        row["s3"] = s3by[cid]
                elif cid in EXCL:
                    row.update(pair="left out", reason=EXCL[cid])
                else:
                    j = job_output(cid)
                    if j is None:
                        row.update(pair="no attempt", reason="No output found")
                    else:
                        items = j.get("items", [])
                        ok = [i for i in items if not i.get("skip_reason")]
                        sk = [i for i in items if i.get("skip_reason")]
                        row["pair"] = "case item only" if len(ok) == 1 else "skipped"
                        r = sk[0]["skip_reason"] if sk else j.get("skip_reason", "")
                        row["reason"] = re.split(r"(?<=[.;])\s", r)[0][:160]
            cases.append(row)
    items = [dict(id=cid, variant=i.get("variant"), verdict=i.get("verdict"))
             for cid, d in pairs.items() for i in d.get("items", [])]
    s3rows = [dict(id=r["id"], expected=r["expected"], verdict=r["verdict"], correct=r["correct"],
                   grounded=r["quotes_grounded"]) for r in s3]
    data = json.dumps(dict(cases=cases, items=items, pair_files=len(pairs), s3=s3rows)).replace("</", "<\\/")
    html = (ROOT / "dashboard/template.html").read_text()
    html = html.replace("__DATA__", data).replace("__DATE__", datetime.date.today().strftime("%b %-d, %Y"))
    (ROOT / "dashboard/index.html").write_text(html)
    print(f"{len(cases)} cases, {len(pairs)} pairs -> dashboard/index.html")


main()
