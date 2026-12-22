"""Compare ONNX and PyTorch against the same read-only pgvector snapshot.

python -m experiments.compare_database local  # localhost DATABASE_URL
python -m experiments.compare_database neon   # NEON_DATABASE_URL
"""
import argparse
import json
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv


def ranking(conn, vector):
    literal = "[" + ",".join(map(str, vector)) + "]"
    return conn.execute(
        """SELECT id, 1 - (embedding <=> %s::vector) AS similarity
           FROM active_document_chunks ORDER BY embedding <=> %s::vector, id LIMIT 10""",
        (literal, literal),
    ).fetchall()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=["local", "neon"])
    target = parser.parse_args().target
    load_dotenv()
    key = "NEON_DATABASE_URL" if target == "neon" else "DATABASE_URL"
    url = os.getenv(key)
    if not url:
        raise SystemExit(f"Set {key} in .env")
    host = psycopg.conninfo.conninfo_to_dict(url).get("host", "")
    if target == "neon" and not host.endswith(".neon.tech"):
        raise SystemExit("Expected a Neon database host")
    if target == "local" and host not in {"localhost", "127.0.0.1"}:
        raise SystemExit("Expected local PostgreSQL")

    os.environ.update(EMBEDDING_BACKEND="onnx", EMBEDDING_BATCH_SIZE="4")
    from app.embeddings.embedder import load_backend, model

    torch = load_backend("torch", 4)
    dataset = Path(__file__).resolve().parents[1] / "data/evaluation_dataset_expansion_v1.json"
    questions = json.loads(dataset.read_text("utf-8"))["queries"]
    pairs = [(q["qid"], torch.embed_query(q["query"]), model.embed_query(q["query"]))
             for q in questions]
    exact = dict.fromkeys((5, 6, 10), 0)
    overlap = dict.fromkeys(exact, 0)
    flips = 0
    max_delta = 0.0
    with psycopg.connect(url, connect_timeout=15) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '20s'")
        if conn.execute("SHOW transaction_read_only").fetchone()[0] != "on":
            raise RuntimeError("Expected read-only connection")
        count, documents = conn.execute(
            "SELECT count(*), count(DISTINCT document_id) FROM active_document_chunks"
        ).fetchone()
        print(f"{target}: {count} chunks across {documents} indexed documents")
        if count < 10 or not pairs:
            raise SystemExit("Need at least ten chunks and one question")
        for qid, reference, candidate in pairs:
            a, b = ranking(conn, reference), ranking(conn, candidate)
            ids_a, ids_b = [r[0] for r in a], [r[0] for r in b]
            if ids_a != ids_b:
                print(f"{qid}: different top-10 order or membership")
            for k in exact:
                exact[k] += ids_a[:k] == ids_b[:k]
                overlap[k] += len(set(ids_a[:k]) & set(ids_b[:k]))
            flips += (a[0][1] < 0.40) != (b[0][1] < 0.40)
            scores = dict(a)
            for chunk_id, score in b:
                if chunk_id in scores:
                    max_delta = max(max_delta, abs(scores[chunk_id] - score))
    n = len(pairs)
    for k in exact:
        print(f"Top {k}: identical {exact[k]}/{n}, overlap {overlap[k]}/{k*n}")
    print(f"Max shared score delta {max_delta:.10f}, threshold changes {flips}/{n}")


if __name__ == "__main__":
    main()
