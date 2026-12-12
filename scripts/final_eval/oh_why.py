"""Compare OpenHands vs pi trials: steps, LLM call latency, tokens, timeouts."""
import glob, json, os, statistics as st, sys, datetime as dt
def ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None
for job in sys.argv[1:]:
    rows = []
    for t in glob.glob(job + "/*__*/"):
        try: r = json.load(open(t + "result.json"))
        except Exception: continue
        exc = (r.get("exception_info") or {}).get("exception_type")
        ar = r.get("agent_result") or {}
        ae = r.get("agent_execution") or {}
        dur = (ts(ae.get("finished_at")) - ts(ae.get("started_at"))).total_seconds() if ae.get("finished_at") and ae.get("started_at") else None
        ncomp = len(glob.glob(t + "agent/completions/*")) if os.path.isdir(t + "agent/completions") else None
        steps = None
        try:
            tr = json.load(open(t + "agent/trajectory.json"))
            steps = len(tr.get("steps", tr)) if isinstance(tr, (dict, list)) else None
        except Exception: pass
        rows.append((exc, dur, ar.get("n_input_tokens"), ar.get("n_output_tokens"), ncomp, steps))
    to = [r for r in rows if r[0] == "AgentTimeoutError"]; ok = [r for r in rows if r[0] is None]
    def md(v): v = [x for x in v if x is not None]; return f"{st.median(v):.0f}" if v else "-"
    print(f"{os.path.basename(job)}: n={len(rows)} timeouts={len(to)}")
    for name, g in (("finished", ok), ("timeout", to)):
        print(f"  {name:8} n={len(g):3} median dur {md([r[1] for r in g])}s  in_tok {md([r[2] for r in g])}  out_tok {md([r[3] for r in g])}  llm_calls {md([r[4] for r in g])}  traj_steps {md([r[5] for r in g])}")
