"""Integration checks for a disposable pgvector database with database/schema.sql applied."""
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pymupdf
import pytest
from fastapi.testclient import TestClient
from langchain_core.runnables import RunnableLambda


@pytest.fixture
def version_db(monkeypatch, tmp_path):
    dsn = os.getenv("VERSION_TEST_DSN")
    if not dsn:
        pytest.skip("Set VERSION_TEST_DSN to a disposable local database")
    info = psycopg.conninfo.conninfo_to_dict(dsn)
    if info.get("host") != "127.0.0.1" or info.get("dbname") != "rag_versions_test":
        pytest.fail("Use a disposable local database named rag_versions_test")
    monkeypatch.setenv("DATABASE_URL", dsn)
    monkeypatch.setenv("GROQ_API_KEY", "offline-test")
    from app.database import connection
    from app.api.routes import documents

    monkeypatch.setattr(connection, "DATABASE_URL", dsn)
    monkeypatch.setattr(documents, "UPLOAD_DIR", tmp_path)
    with psycopg.connect(dsn, autocommit=True) as conn:
        yield conn
    assert not list(tmp_path.iterdir())


def pdf(text):
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), text)
        return doc.tobytes()


def test_document_lifecycle(version_db, monkeypatch):
    from app.api.main import app
    from app.generation import generator
    from app.retrieval.retriever import retrieve_documents

    token = uuid4().hex
    first, second = pdf("Earlier report " + token), pdf("Revised report " + token)
    client = TestClient(app)

    def post(name, content, path="/documents/upload"):
        return client.post(path, files={"file": (name, content, "application/pdf")})

    created = post("../Q1 Report.pdf", first).json()
    doc_id = created["document_id"]
    assert (created["filename"], created["version"]) == ("Q1 Report.pdf", 1)
    duplicate = post("renamed.pdf", first).json()
    assert duplicate["status"] == "SKIPPED" and duplicate["document_id"] == doc_id
    other = post("Q1 Report.pdf", pdf("Different report")).json()
    assert other["document_id"] != doc_id
    versions = f"/documents/{doc_id}/versions"
    v1 = versions + "?expected_version=1"
    assert post("same.pdf", first, v1).json()["status"] == "SKIPPED"
    assert post("new.pdf", second, versions).status_code == 422
    assert post("new.pdf", second, "/documents/0/versions?expected_version=1").status_code == 404
    updated = post("Q2 Report.pdf", second, v1).json()
    assert (updated["document_id"], updated["version"]) == (doc_id, 2)
    assert post("stale.pdf", first, v1).status_code == 409
    assert post("conflict.pdf", second, f"/documents/{other['document_id']}/versions?expected_version=1").status_code == 409
    history = client.get(versions).json()
    assert [(r["version"], r["filename"], r["chunks"]) for r in history] == [
        (2, "Q2 Report.pdf", 1), (1, "Q1 Report.pdf", 1)]
    listing = client.get("/documents").json()["documents"]
    assert [d for d in listing if d["document_id"] == doc_id] == [history[0]]
    question = "Revised report " + token
    hits = retrieve_documents(question, top_k=10000)
    assert [h["metadata"]["version"] for h in hits if h["metadata"]["document_id"] == doc_id] == [2]
    monkeypatch.setattr(generator, "llm", RunnableLambda(lambda _: "Report [1]"))
    response = client.post("/query", json={"question": question}).json()
    assert response["sources"] == [dict(document_id=doc_id, version=2, filename="Q2 Report.pdf", page=1)]
    assert "[Source: Q2 Report.pdf, Page: 1]" in response["answer"]


def test_atomicity_and_concurrency(version_db):
    from app.database.vector_store import DocumentConflict, store_embeddings

    def save(i, digest, **options):
        return store_embeddings(
            [{"text": str(i), "metadata": {"page": 1}, "embedding": [1.0] * 384}],
            uuid4().hex, digest, filename="concurrent.pdf", **options)

    digest = uuid4().hex * 2
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda i: save(i, digest), range(2)))
    assert sorted(r["status"] for r in results) == ["SKIPPED", "STORED"]
    doc_id = results[0]["document_id"]
    assert results[1]["document_id"] == doc_id
    target = dict(document_id=doc_id, expected_version=1)
    with pytest.raises(psycopg.DataError):
        store_embeddings([{"text": "bad", "metadata": {}, "embedding": [1.0]}],
                         "unused", uuid4().hex * 2, filename="invalid.pdf", **target)
    assert version_db.execute("SELECT current_version, content_hash FROM documents WHERE document_id=%s",
                              (doc_id,)).fetchone() == (1, digest)
    assert version_db.execute("SELECT count(*) FROM document_versions WHERE document_id=%s",
                              (doc_id,)).fetchone() == (1,)

    def replace(i):
        try:
            return save(i, uuid4().hex * 2, **target)["version"]
        except DocumentConflict:
            return -1

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(replace, range(2))) == [-1, 2]


def test_legacy_name_recovery(version_db):
    from app.api.main import app
    from app.database.vector_store import store_embeddings
    from app.ingestion.pipeline import version_hash
    from hashlib import sha256

    filename = f"{uuid4().hex}.pdf"
    source = "data/uploads/" + filename
    content = pdf("Archived report")
    original = store_embeddings(
        [{"text": "Archived report", "metadata": {"page": 1}, "embedding": [1.0] * 384}],
        source, version_hash(sha256(content).hexdigest()),
    )
    doc_id = original["document_id"]
    sql = "SELECT id FROM document_chunks WHERE document_id = %s"
    before = version_db.execute(sql, (doc_id,)).fetchall()
    response = TestClient(app).post(
        f"/documents/{doc_id}/versions?expected_version=1",
        files={"file": ("Archived report.pdf", content, "application/pdf")},
    )
    assert response.status_code == 200
    assert response.json()["filename"] == "Archived report.pdf"
    assert response.json()["version"] == 1
    assert before == version_db.execute(sql, (doc_id,)).fetchall()
    assert version_db.execute("SELECT source FROM documents WHERE document_id = %s",
                              (doc_id,)).fetchone() == (source,)
