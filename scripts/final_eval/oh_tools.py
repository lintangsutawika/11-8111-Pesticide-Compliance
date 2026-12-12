import collections, glob, json, sys
for job in sys.argv[1:]:
    for status in ("AgentTimeoutError", None):
        c = collections.Counter(); n = 0; pdfcalls = 0; ans = 0
        for t in glob.glob(job + "/*__*/"):
            try: r = json.load(open(t + "result.json")); tr = json.load(open(t + "agent/trajectory.json"))
            except Exception: continue
            if ((r.get("exception_info") or {}).get("exception_type")) != status: continue
            n += 1
            s = json.dumps(tr)
            ans += "answer.json" in s
            for st in tr.get("steps", []):
                for tc in st.get("tool_calls") or []:
                    name = tc.get("function_name") or tc.get("name") or "?"
                    c[name] += 1
                    args = json.dumps(tc.get("arguments", ""))
                    pdfcalls += ("pdftotext" in args) or ("pypdf" in args)
        if n: print(job.split("/")[-1], status or "finished", "n", n, "tool calls/trial", {k: round(v / n, 1) for k, v in c.most_common(6)}, "pdf-extract calls/trial", round(pdfcalls / n, 1), "trials mentioning answer.json", ans)
