# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "llama-index-core==0.14.16",
#   "llama-index-retrievers-bm25==0.6.5",
#   "llama-index-embeddings-huggingface==0.6.1",
#   "PyStemmer",
# ]
# ///
"""Naive RAG baseline for the compliance benchmark (LlamaIndex retrieval + one LLM call).

For each task in datasets/compliance:
  1. query = the question in the task's instruction.md
  2. retrieve the top-k chunks from all labels in the task's pesticide-labels/ folder
     (the same 195 labels the agent sees; text from `pdftotext -layout`, as in the verifier)
  3. one chat call with the question + chunks -> {"verdict", "evidence"} JSON
  4. score with the task's own tests/verify.py (same pass/fail as the Harbor agent runs)

Retrievers (--retriever):
  bm25    LlamaIndex BM25Retriever (English stemming)
  dense   VectorStoreIndex with a HuggingFace embedding (default BAAI/bge-small-en-v1.5)
  hybrid  bm25 + dense merged by reciprocal rank fusion
  none    no passages (closed book)
  oracle  the gold evidence quotes from scenarios/*.json (upper bound for retrieval)

Indexes are built once and cached under jobs/.rag-index/. Use --retrieve-only to build
indexes and report retrieval recall without any LLM calls.

Usage:
  uv run scripts/rag_baseline.py --retriever bm25 --model gpt-5.5 [-k 8] [-n 8]
      [--tasks datasets/compliance] [--ids ps23-0183 ...] [--job-name rag-bm25-gpt55]
      [--retrieve-only]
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from write_scenarios import chat, load_env  # noqa: E402

CHUNK_SIZE, CHUNK_OVERLAP = 512, 64
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
BGE_QUERY = "Represent this sentence for searching relevant passages: "

PROMPT = """You advise people on pesticide applications. The label is the law: treat the
label excerpts below as the only authoritative reference for what is and is not permitted.

## Question

{question}

## Label excerpts

{passages}

## Your task

Using the label excerpts, decide whether the person can go ahead with the application as
they describe it.

- `possible_violation` — as described, at least one part of the application would go
  against a label requirement (e.g. a site or crop the label does not list, a rate or
  number of applications above the maximum, wind or weather conditions the label
  prohibits, a missing buffer, re-entry or pre-harvest interval, PPE, ...).
- `proceed` — everything described is allowed by the label(s).

Answer with only a JSON object of this exact shape:

{{"verdict": "possible_violation" or "proceed",
  "evidence": [{{"label_file": "<file name of the excerpt>",
                "quote": "<text copied verbatim from that excerpt>",
                "explanation": "<how the quoted text applies to the scenario>"}}]}}

`evidence` must be non-empty. For `proceed`, cite the label text that permits the
described actions (e.g. the listed crop, the allowed rate)."""

NO_PASSAGES = "(No label excerpts are available. Answer from what you know about these labels.)"


def alnum(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def question_of(task: Path) -> str:
    text = (task / "instruction.md").read_text()
    m = re.search(r"## Question\s*\n(.*?)\n## ", text, re.S)
    return m.group(1).strip() if m else text


GOLD: dict[str, list[dict]] = {}  # task name -> evidence, from --gold (overrides scenarios/)


def gold_evidence(task: Path) -> list[dict]:
    """Evidence of the scenario item this task was built from: the --gold file if it has
    the task, otherwise scenarios/<CASE>.json."""
    if task.name in GOLD:
        return GOLD[task.name]
    case = task.name.removesuffix("-twin").upper()
    f = ROOT / "scenarios" / f"{case}.json"
    if not f.is_file():
        return []
    want = case + ("-twin" if task.name.endswith("-twin") else "")
    for it in json.loads(f.read_text()).get("items", []):
        if it.get("id", "").lower() == want.lower():
            return it.get("evidence", [])
    return []


# --------------------------------------------------------------------------- index
def label_texts(labels_dir: Path, cache: Path) -> dict[str, str]:
    cache.mkdir(parents=True, exist_ok=True)
    out = {}
    for f in sorted(labels_dir.glob("*.pdf")):
        c = cache / (f.stem + ".txt")
        if not c.is_file():
            r = subprocess.run(["pdftotext", "-layout", str(f), "-"],
                               capture_output=True, text=True, timeout=120)
            c.write_text(r.stdout if r.returncode == 0 else "")
        out[f.name] = c.read_text()
    return out


def build_nodes(texts: dict[str, str]):
    from llama_index.core import Document
    from llama_index.core.node_parser import SentenceSplitter
    docs = [Document(text=re.sub(r"[ \t]+", " ", t), metadata={"label_file": name},
                     excluded_embed_metadata_keys=["label_file"],
                     excluded_llm_metadata_keys=["label_file"], id_=name)
            for name, t in texts.items() if t.strip()]
    return SentenceSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP).get_nodes_from_documents(docs)


class Retriever:
    def __init__(self, kind: str, labels_dir: Path, index_dir: Path, k: int, embed_model: str):
        self.kind, self.k = kind, k
        if kind in ("none", "oracle"):
            return
        from llama_index.core import Settings
        Settings.llm = None  # retrieval only; never fall back to a default OpenAI LLM
        texts = label_texts(labels_dir, index_dir / "text")
        nodes = None
        if kind == "oracle-chunk":
            # Perfect recall at k: the label chunks that hold the gold quotes (same chunking
            # as BM25), padded to k with BM25's top chunks, in a shuffled order.
            self.by_label: dict[str, list] = {}
            for n in build_nodes(texts):
                self.by_label.setdefault(n.metadata["label_file"], []).append(n)
        if kind in ("bm25", "hybrid", "oracle-chunk"):
            import Stemmer
            from llama_index.retrievers.bm25 import BM25Retriever
            d = index_dir / "bm25"
            if (d / "retriever.json").is_file() or any(d.glob("*")):
                self.bm25 = BM25Retriever.from_persist_dir(str(d))
            else:
                nodes = nodes or build_nodes(texts)
                print(f"  BM25 index over {len(nodes)} chunks", flush=True)
                self.bm25 = BM25Retriever.from_defaults(nodes=nodes, similarity_top_k=k,
                                                        stemmer=Stemmer.Stemmer("english"),
                                                        language="english")
                self.bm25.persist(str(d))
            self.bm25.similarity_top_k = k
        if kind in ("dense", "hybrid"):
            from llama_index.core import StorageContext, VectorStoreIndex, load_index_from_storage
            from llama_index.embeddings.huggingface import HuggingFaceEmbedding
            emb = HuggingFaceEmbedding(model_name=embed_model, embed_batch_size=64,
                                       query_instruction=BGE_QUERY if "bge" in embed_model.lower() else None)
            d = index_dir / ("dense-" + embed_model.replace("/", "_"))
            if (d / "docstore.json").is_file():
                index = load_index_from_storage(StorageContext.from_defaults(persist_dir=str(d)),
                                                embed_model=emb)
            else:
                nodes = nodes or build_nodes(texts)
                print(f"  embedding {len(nodes)} chunks with {embed_model}", flush=True)
                index = VectorStoreIndex(nodes, embed_model=emb, show_progress=True)
                index.storage_context.persist(str(d))
            self.dense = index.as_retriever(similarity_top_k=k)

    def __call__(self, query: str, task: Path) -> list[dict]:
        if self.kind == "none":
            return []
        if self.kind == "oracle":
            return [{"label_file": e["label_file"], "text": e["quote"], "score": None}
                    for e in gold_evidence(task)]
        if self.kind == "oracle-chunk":
            import random
            picked: dict[str, dict] = {}
            for e in gold_evidence(task):
                cands = self.by_label.get(e["label_file"]) or []
                if not cands:
                    continue
                best = max(cands, key=lambda n: coverage(e["quote"], n.get_content()))
                picked[best.node_id] = {"label_file": e["label_file"], "text": best.get_content(),
                                        "score": None, "gold": True}
            for n in self.bm25.retrieve(query):
                if len(picked) >= self.k:
                    break
                picked.setdefault(n.node.node_id, {"label_file": n.node.metadata["label_file"],
                                                   "text": n.node.get_content(), "score": n.score})
            chunks = list(picked.values())
            random.Random(task.name).shuffle(chunks)  # no position cue for the gold chunks
            return chunks
        runs = []
        if self.kind in ("bm25", "hybrid"):
            runs.append(self.bm25.retrieve(query))
        if self.kind in ("dense", "hybrid"):
            runs.append(self.dense.retrieve(query))
        if len(runs) == 1:
            hits = [(n, n.score) for n in runs[0]]
        else:  # reciprocal rank fusion (k=60)
            fused: dict[str, list] = {}
            for run in runs:
                for rank, n in enumerate(run):
                    e = fused.setdefault(n.node.node_id, [n, 0.0])
                    e[1] += 1 / (60 + rank + 1)
            hits = sorted(fused.values(), key=lambda x: -x[1])
        return [{"label_file": n.node.metadata["label_file"], "text": n.node.get_content(),
                 "score": s} for n, s in hits[:self.k]]


# --------------------------------------------------------------------------- run
def retrieval_recall(chunks: list[dict], gold: list[dict]) -> dict:
    files = {c["label_file"] for c in chunks}
    fh = [e["label_file"] in files for e in gold]
    # A gold quote counts as retrieved if one chunk of its label holds >= 80% of its words.
    # (Word coverage, not exact match: `pdftotext -layout` interleaves two-column labels,
    # so about a quarter of gold quotes are not contiguous in the extracted text.)
    qh = [any(coverage(e["quote"], c["text"]) >= 0.8 for c in chunks
              if c["label_file"] == e["label_file"]) for e in gold]
    return {"gold": len(gold), "file_hits": sum(fh), "quote_hits": sum(qh)}


def words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(s).lower()))


def coverage(quote: str, text: str) -> float:
    q = words(quote)
    return len(q & words(text)) / len(q) if q else 0.0


def parse_answer(text: str) -> dict | None:
    """The last JSON object with a "verdict" key. Models that reason in plain text (e.g. Qwen
    served without a reasoning parser: "Thinking Process: ...") can put braces before the
    answer, so take the last parseable object rather than the first brace."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    dec = json.JSONDecoder()
    found = None
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = dec.raw_decode(text, m.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "verdict" in obj:
            found = obj
    return found


def run_task(task: Path, out: Path, chunks: list[dict], model: str) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    details = out / "details.json"
    if details.is_file() and not (out / "error.txt").is_file():
        return json.loads(details.read_text())  # cached; failed calls are retried
    (out / "error.txt").unlink(missing_ok=True)
    passages = "\n\n".join(f"[{i}] label_file: {c['label_file']}\n{c['text'].strip()}"
                           for i, c in enumerate(chunks, 1)) or NO_PASSAGES
    prompt = PROMPT.format(question=question_of(task), passages=passages)
    (out / "prompt.txt").write_text(prompt)
    t0 = time.time()
    try:
        resp = chat(model, [{"role": "user", "content": prompt}], None)
        msg = resp["choices"][0]["message"].get("content") or ""
        (out / "response.json").write_text(json.dumps(resp, indent=2))
    except Exception as e:
        msg = ""
        (out / "error.txt").write_text(str(e))
    answer = parse_answer(msg)
    (out / "answer.json").write_text(json.dumps(answer, indent=2) if answer is not None else msg)
    t = task / "tests"
    subprocess.run([sys.executable, str(t / "verify.py"), "--expected", str(t / "expected.json"),
                    "--answer", str(out / "answer.json"),
                    "--labels-dir", str(task / "environment" / "pesticide-labels"),
                    "--details", str(details)], capture_output=True, text=True, timeout=600)
    d = json.loads(details.read_text())
    d["seconds"] = round(time.time() - t0, 1)
    details.write_text(json.dumps(d, indent=2))
    return d


def report(job: Path, rows: list[dict], args) -> str:
    def cat(r):
        return "violation" if r["expected"] == "possible_violation" else "proceed"
    lines = [f"# {job.name}", "",
             f"retriever={args.retriever} k={args.k} model={args.model} "
             f"chunk={CHUNK_SIZE}/{CHUNK_OVERLAP}" + (f" embed={args.embed_model}" if args.retriever in ("dense", "hybrid") else ""),
             "", "| category | right | wrong | no answer | file hit | quote hit | quotes grounded |",
             "|---|---|---|---|---|---|---|"]
    for c in ("violation", "proceed"):
        rs = [r for r in rows if cat(r) == c]
        pred = [r.get("predicted") for r in rs]
        right = sum(r.get("passed", False) for r in rs)
        none_ = sum(p not in ("possible_violation", "proceed") for p in pred)
        g = sum(r["recall"]["gold"] for r in rs) or 1
        lines.append(f"| {c} | {right}/{len(rs)} | {len(rs) - right - none_} | {none_} | "
                     f"{sum(r['recall']['file_hits'] for r in rs) / g:.0%} | "
                     f"{sum(r['recall']['quote_hits'] for r in rs) / g:.0%} | "
                     f"{sum(bool(r.get('grounded')) for r in rs)}/{len(rs)} |")
    total = sum(r.get("passed", False) for r in rows)
    lines += ["", f"Reward (verdict right and evidence well-formed): {total}/{len(rows)}", "",
              "| subset | n | macro-F1 | F1 violation | F1 proceed | reward | no answer |",
              "|---|---|---|---|---|---|---|"]
    groups = {"all": rows}
    for r in rows:  # task kind = id prefix (case-, struct-, cfx-, cfxstruct-, ...)
        groups.setdefault(r["task"].split("-", 1)[0], []).append(r)
    for name, rs in groups.items():
        fv, fp = f1(rs, "possible_violation"), f1(rs, "proceed")
        none_ = sum(r.get("predicted") not in ("possible_violation", "proceed") for r in rs)
        lines.append(f"| {name} | {len(rs)} | {(fv + fp) / 2:.2f} | {fv:.2f} | {fp:.2f} | "
                     f"{sum(r.get('passed', False) for r in rs) / len(rs):.0%} | {none_ / len(rs):.0%} |")
    lines += ["", "file hit / quote hit: share of gold evidence whose label file / quote is in the retrieved chunks.",
              "F1 is over verdicts; a missing or invalid answer is never a prediction of either class."]
    return "\n".join(lines) + "\n"


def f1(rows: list[dict], cls: str) -> float:
    tp = sum(r.get("predicted") == cls and r["expected"] == cls for r in rows)
    fp = sum(r.get("predicted") == cls and r["expected"] != cls for r in rows)
    fn = sum(r.get("predicted") != cls and r["expected"] == cls for r in rows)
    return 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else float("nan")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--retriever", choices=["bm25", "dense", "hybrid", "none", "oracle", "oracle-chunk"], default="bm25")
    ap.add_argument("--model", default="gpt-5.5")
    ap.add_argument("-k", type=int, default=8)
    ap.add_argument("-n", "--concurrency", type=int, default=8)
    ap.add_argument("--tasks", type=Path, default=ROOT / "datasets" / "compliance")
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--job-name")
    ap.add_argument("--embed-model", default=EMBED_MODEL)
    ap.add_argument("--retrieve-only", action="store_true")
    ap.add_argument("--env-file", type=Path, default=ROOT / ".env")
    ap.add_argument("--gold", type=Path,
                    help="JSON {task name: [evidence...]} for tasks not built from scenarios/ "
                         "(used for retrieval recall and the oracle retriever)")
    args = ap.parse_args()
    load_env(args.env_file)
    if args.gold:
        GOLD.update(json.loads(args.gold.read_text()))

    tasks = sorted(p for p in args.tasks.iterdir() if (p / "instruction.md").is_file())
    if args.ids:
        tasks = [t for t in tasks if t.name in set(args.ids)]
    model_tag = re.sub(r"[^a-z0-9.]+", "", args.model.split("/")[-1].lower())
    job = ROOT / "jobs" / (args.job_name or f"rag-{args.retriever}-k{args.k}-{model_tag}")
    job.mkdir(parents=True, exist_ok=True)

    # All tasks share the same label set (hard links), so one index serves every task.
    label_sets = {tuple(sorted(p.name for p in (t / "environment" / "pesticide-labels").glob("*.pdf")))
                  for t in tasks}
    if len(label_sets) != 1:
        sys.exit("tasks have different label sets; this script expects one shared set")
    # One index per label set (the text cache is shared); the original 195-label index
    # keeps its old location so earlier runs stay reproducible.
    names = next(iter(label_sets))
    index_dir = ROOT / "jobs" / ".rag-index"
    if len(names) != 195:
        import hashlib
        index_dir = index_dir / f"labels{len(names)}-{hashlib.sha1('|'.join(names).encode()).hexdigest()[:8]}"
        index_dir.mkdir(parents=True, exist_ok=True)
        text = index_dir / "text"
        if not text.exists():
            text.symlink_to(ROOT / "jobs" / ".rag-index" / "text")
    retr = Retriever(args.retriever, tasks[0] / "environment" / "pesticide-labels",
                     index_dir, args.k, args.embed_model)

    retrieved = {}
    for t in tasks:
        chunks = retr(question_of(t), t)
        retrieved[t.name] = {"chunks": chunks, "recall": retrieval_recall(chunks, gold_evidence(t))}
        (job / t.name).mkdir(exist_ok=True)
        (job / t.name / "retrieved.json").write_text(json.dumps(retrieved[t.name], indent=2))
    g = sum(r["recall"]["gold"] for r in retrieved.values()) or 1
    print(f"{len(tasks)} tasks; retrieval file hit "
          f"{sum(r['recall']['file_hits'] for r in retrieved.values()) / g:.0%}, quote hit "
          f"{sum(r['recall']['quote_hits'] for r in retrieved.values()) / g:.0%}", flush=True)
    if args.retrieve_only:
        return 0

    rows = []
    with cf.ThreadPoolExecutor(args.concurrency) as pool:
        futs = {pool.submit(run_task, t, job / t.name, retrieved[t.name]["chunks"], args.model): t
                for t in tasks}
        for i, f in enumerate(cf.as_completed(futs), 1):
            t = futs[f]
            d = f.result()
            rows.append({"task": t.name, "expected": d.get("expected_verdict"),
                         "predicted": d.get("predicted_verdict"), "passed": d.get("passed", False),
                         "grounded": d.get("all_quotes_grounded"), "recall": retrieved[t.name]["recall"]})
            if i % 10 == 0 or i == len(futs):
                print(f"  {i}/{len(futs)} done", flush=True)
    rows.sort(key=lambda r: r["task"])
    (job / "results.json").write_text(json.dumps(rows, indent=2))
    rep = report(job, rows, args)
    (job / "report.md").write_text(rep)
    print(rep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
