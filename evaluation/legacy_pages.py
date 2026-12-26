"""Private opt-in page benchmark. Only reads an isolated, restored library."""
import hashlib
import json
import os
from contextlib import nullcontext
from pathlib import Path
from statistics import mean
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
    results = []
    for q in questions:
        expected = set(q["expected_pages"])
        if not expected:
            continue
        with patch.object(retriever, "get_connection", lambda: nullcontext(db)):
            chunks = retriever.retrieve_documents(q["question"], top_k=60, owner_sub=owner)
        unique = {}
        for c in chunks:
            key = hashlib.sha256(c["text"].encode()).digest()
            unique.setdefault(key, c)
        result = {"id": q["id"]}
        for mode, ranking in (("production", chunks), ("distinct_text", list(unique.values()))):
            selected = ranking[:6]
            pages = {c["metadata"]["page"] for c in selected
                     if names[c["metadata"]["document_id"]] == q["expected_source"]}
            result[mode] = len(pages & expected) / len(expected)
        result["repeats"] = len(chunks[:6]) - len({c["text"] for c in chunks[:6]})
        results.append(result)
    return {"active_documents": len(names), "answerable": len(results),
            "mean_expected_page_recall": {mode: mean(r[mode] for r in results)
                                          for mode in ("production", "distinct_text")},
            "repeated_slots": sum(r["repeats"] for r in results), "cases": results}


if __name__ == "__main__":
    os.environ.update(DATABASE_URL=os.environ["VERSION_TEST_DSN"], PYTHON_DOTENV_DISABLED="1",
                      EMBEDDING_BACKEND="onnx", LOG_LEVEL="WARNING")
    with database() as connection:
        connection.execute("SET TRANSACTION READ ONLY")
        print(json.dumps(evaluate(connection), indent=2))
