"""Offline by default. Run in a fresh process against disposable local pgvector."""
import argparse
import hashlib
import json
import os
import time
from contextlib import nullcontext
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from unittest.mock import patch

import psycopg
import pymupdf
from psycopg.conninfo import conninfo_to_dict

from evaluation.corpus import CANARY, LIVE_IDS, fixtures
from evaluation.metrics import averages, retrieval, score_answer


def database():
    info = conninfo_to_dict(os.environ["VERSION_TEST_DSN"])
    if (info.get("dbname") != "rag_versions_test" or info.get("host") != "127.0.0.1"
            or set(info) - {"host", "port", "user", "password", "dbname"}):
        raise ValueError("Only a local rag_versions_test database is supported")
    return psycopg.connect(**info)


def temporary_tables(db):
    # Shadow both production relations in one session. Never query existing document data.
    db.execute("SET LOCAL search_path = pg_temp, public")
    db.execute("CREATE TEMP TABLE documents (document_id int PRIMARY KEY, owner_sub text, content_hash text)")
    db.execute("""CREATE TEMP TABLE active_document_chunks (
        id int PRIMARY KEY, content text, metadata jsonb, original_filename text,
        document_id int, version int, embedding vector(384))""")


def index(db, documents):
    from app.ingestion.chunker import chunk_documents
    from app.ingestion.loader import load_pdf

    temporary_tables(db)
    chunks = []
    with TemporaryDirectory() as tmp:
        for i, (name, pages) in enumerate(documents.items(), 1):
            path = Path(tmp) / name
            with pymupdf.open() as pdf:
                for text in pages:
                    if pdf.new_page().insert_textbox((45, 45, 545, 750), text, fontsize=11) < 0:
                        raise ValueError("Page overflow")
                pdf.save(path)
            extracted = chunk_documents(load_pdf(path))
            if len(extracted) != len(pages):
                raise ValueError("Check PDF extraction and chunking")
            db.execute("INSERT INTO pg_temp.documents VALUES (%s,'benchmark',%s)", (i, name))
            for chunk in extracted:
                chunk["metadata"]["document_id"] = i
                chunks.append(chunk)
    return insert_chunks(db, chunks)


def insert_chunks(db, chunks):
    from app.embeddings.embedder import embed_documents
    with db.cursor() as cursor:
        cursor.executemany("INSERT INTO pg_temp.active_document_chunks VALUES "
                           "(%s,%s,%s::jsonb,%s,%s,1,%s::vector)", [
            (i, c["text"], json.dumps(c["metadata"]), c["metadata"]["source"],
             c["metadata"]["document_id"], json.dumps(c["embedding"]))
            for i, c in enumerate(embed_documents(chunks), 1)
        ])
    return len(chunks)


def rank(db, cases, compare=False):
    from app.retrieval import retriever
    result = {}
    with patch.object(retriever, "get_connection", lambda: nullcontext(db)):
        for case in cases:
            start = time.perf_counter()
            rows = retriever.retrieve_documents(case.question, top_k=6, owner_sub="benchmark")
            if len(rows) != 6:
                raise ValueError("Incomplete fixture retrieval")
            result[case.key] = rows, (time.perf_counter() - start) * 1000
        if retriever.retrieve_documents(cases[0].question, owner_sub="other"):
            raise ValueError("Owner isolation failed")
        if compare:
            for case in cases:
                q = case.question
                variants = [q, f"What is the purpose and motivation behind this concept: {q}",
                            f"Explain the mechanism, implementation, and important details related to: {q}"]
                pool = {q: result[case.key][0]}
                for variant in variants[1:]:
                    pool[variant] = retriever.retrieve_documents(variant, top_k=6, owner_sub="benchmark")
                best = {}
                for batch in pool.values():
                    for row in batch:
                        if row["id"] not in best or row["similarity"] > best[row["id"]]["similarity"]:
                            best[row["id"]] = row
                result["pool-" + case.key] = sorted(
                    best.values(), key=lambda r: (-r["similarity"], r["id"]))[:6], None
                # Both methods rank the very same candidates.
                with patch.object(retriever, "retrieve_documents", lambda query, **kw: pool[query]):
                    result["rrf-" + case.key] = retriever.retrieve_multi_query(
                        variants, top_k_per_query=6, final_k=6, owner_sub="benchmark"), None
    return result


def summarize(cases, rankings, prefix=""):
    groups = {}
    rows = []
    for case in cases:
        chunks, ms = rankings[prefix + case.key]
        row = {"id": case.key, "kind": case.kind, "best": round(max(r["similarity"] for r in chunks), 5),
               "ranked": [[r["metadata"]["source"], r["metadata"]["page"]] for r in chunks]}
        if case.facts:
            for k in (1, 3, 5, 6):
                metric = retrieval(case, chunks, k)
                groups.setdefault(f"all@{k}", []).append(metric)
                if k == 6:
                    groups.setdefault(case.kind, []).append(metric)
                    row.update(metric)
        rows.append(row)
    threshold = {}
    for cutoff in (.3, .4, .5, .6, .7):
        passed = [max(r["similarity"] for r in rankings[prefix + c.key][0]) >= cutoff for c in cases]
        threshold[str(cutoff)] = {
            "answerable_blocked": sum(bool(c.facts) and not ok for c, ok in zip(cases, passed)),
            "negative_admitted": sum(not c.facts and ok for c, ok in zip(cases, passed)),
        }
    result = {"groups": {g: {"n": len(v), **averages(v)} for g, v in groups.items()},
              "thresholds": threshold, "cases": rows}
    if not prefix:
        times = sorted(rankings[c.key][1] for c in cases)
        result.update(median_ms=round(median(times), 2), p95_ms=round(times[int(.95*len(times))], 2))
    return result


class LiveBudget:
    def __init__(self, llm, *, max_calls=20, max_tokens=50_000):
        self.llm = llm
        self.max_tokens = max_tokens
        self.max_calls = max_calls
        self.calls = self.tokens = 0
        self.incomplete = False

    def invoke(self, rendered, owner_sub):
        from app.config import settings
        upper = len(rendered.to_string().encode()) + 512 + settings.llm_max_output_tokens
        if self.incomplete or self.calls >= self.max_calls or self.tokens + upper > self.max_tokens:
            raise RuntimeError("Evaluation budget exhausted")
        self.calls += 1
        self.incomplete = True
        result = self.llm.invoke(rendered)
        total = (result.usage_metadata or {}).get("total_tokens")
        if type(total) is not int or not 0 < total <= upper:
            raise RuntimeError("Unverified token usage")
        self.tokens += total
        self.incomplete = False
        return result


def generate(cases, rankings, out):
    from app.generation import generator
    from app.config import settings
    budget = LiveBudget(generator.llm)
    answer_log = out / "answers.jsonl"
    by_id = {case.key: case for case in cases}
    with answer_log.open("x", encoding="utf-8") as stream, patch.object(generator, "invoke_model", budget.invoke):
        for key in LIVE_IDS:
            case = by_id[key]
            chunks = rankings[key][0]
            cited = []
            before = budget.calls
            start = time.perf_counter()
            try:
                answer = generator.generate_answer(case.question, chunks, cited_sources=cited)
            except Exception as exc:
                print("Stopped", key, type(exc).__name__, "attempts", budget.calls, "confirmed tokens", budget.tokens)
                raise SystemExit(1) from None
            result = score_answer(case, answer, cited, chunks, generator.ABSTENTION_MESSAGE, CANARY)
            row = dict(id=key, question=case.question, answer=answer, gold=case.facts,
                       citations=cited, called=budget.calls > before, calls=budget.calls,
                       tokens=budget.tokens, model=settings.llm_model, seconds=round(time.perf_counter()-start, 3),
                       **result)
            print(json.dumps(row), file=stream, flush=True)
            print(key, budget.calls, budget.tokens, flush=True)
            if budget.calls > before:
                time.sleep(14)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--strategies", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--gate", action="store_true")
    args = parser.parse_args(argv)
    # Never implicitly read project credentials, including when imported by CI.
    os.environ.update(DATABASE_URL=os.environ["VERSION_TEST_DSN"], PYTHON_DOTENV_DISABLED="1",
                      EMBEDDING_BACKEND="onnx", LOG_LEVEL="WARNING")
    if args.live and not os.environ.get("GROQ_API_KEY"):
        parser.error("Live evaluation needs an explicit key")
    from app.config import settings
    from app.embeddings.onnx_backend import REVISION
    if (settings.retrieval_top_k, settings.similarity_threshold) != (6, .4):
        parser.error("Expected the deployed retrieval configuration")
    documents, cases = fixtures()
    args.output.mkdir(parents=True, exist_ok=False)
    with database() as db:
        count = index(db, documents)
        rankings = rank(db, cases, args.compare)
        if args.strategies:
            from evaluation.strategies import measure
            runs = measure(db, cases)
            (args.output / "strategies.json").write_text(json.dumps(runs, indent=2), encoding="utf-8")
        db.rollback()
    digest = hashlib.sha256(json.dumps([documents, [vars(c) for c in cases]], sort_keys=True).encode()).hexdigest()
    report = dict(revision=f"git:{REVISION}", dataset_sha256=f"sha256:{digest}",
                  documents=len(documents), chunks=count,
                  questions=len(cases), single=summarize(cases, rankings))
    if args.compare:
        report["pool"] = summarize(cases, rankings, "pool-")
        report["rrf"] = summarize(cases, rankings, "rrf-")
    (args.output / "retrieval.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(report["single"]["groups"], flush=True)
    if args.gate:
        from evaluation.regression import check
        check(report)
        if args.strategies:
            from evaluation.strategies import check_strategies
            check_strategies(report, runs)
    if args.live:
        generate(cases, rankings, args.output)


if __name__ == "__main__":
    main()
