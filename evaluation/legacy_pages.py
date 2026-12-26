"""Private opt-in page benchmark. Only reads an isolated, restored library."""
import json
import os
from contextlib import nullcontext
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from unittest.mock import patch

from evaluation.benchmark import database


def evaluate(db):
    from app.ingestion.pipeline import calculate_file_hash, version_hash
    from app.retrieval import retriever

    if db.info.host != "127.0.0.1" or db.info.dbname != "rag_versions_test":
        raise ValueError("Use a restored disposable database")
    data = Path("data")
    questions = json.loads((data / "generation_evaluation_dataset.json").read_text(encoding="utf-8-sig"))["questions"]
    known = {version_hash(calculate_file_hash(data / name)): name
             for name in {q["expected_source"] for q in questions if q["expected_source"]}}
    rows = db.execute("SELECT DISTINCT d.document_id, d.owner_sub, d.content_hash FROM public.documents d "
                      "JOIN public.active_document_chunks c USING(document_id)").fetchall()
    owners = {owner for _, owner, h in rows if h in known}
    if len(owners) != 1 or None in owners:
        raise ValueError("Expected one owner of the labelled PDFs")
    owner = owners.pop()
    names = {i: known.get(h) for i, who, h in rows if who == owner}
    if not set(known.values()).issubset(names.values()):
        raise ValueError("Missing or changed source PDFs")
    from evaluation.strategies import variants
    from app.retrieval.quality import search, missing_evidence
    strategies = variants()
    timings = {mode: [] for mode in strategies}
    negatives = {mode: 0 for mode in strategies}
    blocked = {mode: [] for mode in strategies}
    results = []
    for q in questions:
        expected = set(q["expected_pages"])
        result = {"id": q["id"]}
        for mode, strategy in strategies.items():
            with patch.object(retriever, "get_connection", lambda: nullcontext(db)):
                start = perf_counter()
                selected = search(q["question"], 6, owner, strategy)
            refused = (not selected or max(c["similarity"] for c in selected) < .4 or
                       (strategy.guard and missing_evidence(q["question"], selected)))
            timings[mode].append((perf_counter() - start) * 1000)
            if not expected:
                negatives[mode] += int(not refused)
                continue
            if refused:
                blocked[mode].append(q["id"])
            pages = {c["metadata"]["page"] for c in selected
                     if names[c["metadata"]["document_id"]] == q["expected_source"]}
            result[mode] = len(pages & expected) / len(expected)
            result[mode + "_repeated"] = len(selected) - len({c["text"] for c in selected})
        if expected:
            results.append(result)
    return {"active_documents": len(names), "answerable": len(results),
            "mean_expected_page_recall": {mode: mean(r[mode] for r in results)
                                          for mode in strategies},
            "median_ms": {mode: round(median(times), 2) for mode, times in timings.items()},
            "negative_admitted": negatives, "answerable_blocked": blocked,
            "repeated_slots": {mode: sum(r[mode + "_repeated"] for r in results) for mode in strategies},
            "cases": results}


if __name__ == "__main__":
    os.environ.update(DATABASE_URL=os.environ["VERSION_TEST_DSN"], PYTHON_DOTENV_DISABLED="1",
                      EMBEDDING_BACKEND="onnx", LOG_LEVEL="WARNING")
    with database() as connection:
        connection.execute("SET TRANSACTION READ ONLY")
        print(json.dumps(evaluate(connection), indent=2))
