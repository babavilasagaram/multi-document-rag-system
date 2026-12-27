"""Backend contract tests. No live database or model provider required."""
import hashlib
import json
from unittest.mock import MagicMock, patch

import groq
import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import observability
from app.api import main
from app.api.routes import documents, query
from app.config import Settings, settings
from app.database import connection
from app.embeddings import embedder
from app.generation import generator
from app.ingestion import pipeline


client = TestClient(main.app)
pytestmark = pytest.mark.usefixtures("authenticated_client")
secret = "PRIVATE-SENTINEL"


@pytest.mark.parametrize("values", [
    {"chunk_size": 40, "chunk_overlap": 40}, {"embedding_batch_size": 0},
    {"llm_max_retries": 4}, {"similarity_threshold": 2}, {"db_connect_timeout_seconds": 0},
    {"cors_origins": ["*"]}, {"retrieval_top_k": 0}, {"max_upload_size_mb": 0},
])
def test_invalid_config(values):
    with pytest.raises(ValidationError) as error:
        Settings(groq_api_key=secret, **values)
    assert secret not in str(error.value)


def test_settings_precedence_and_hash(monkeypatch, tmp_path):
    file = tmp_path / "example.env"
    file.write_text("RETRIEVAL_TOP_K=3\nGROQ_API_KEY=" + secret)
    monkeypatch.setenv("RETRIEVAL_TOP_K", "8")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    config = Settings(_env_file=file, chunk_size=800, chunk_overlap=150)
    assert config.retrieval_top_k == 8
    assert config.groq_api_key.get_secret_value() == secret and secret not in repr(config)
    monkeypatch.setattr(pipeline, "settings", config)
    expected = hashlib.sha256(b"example:v2").hexdigest()
    assert pipeline.version_hash("example") == expected
    monkeypatch.setattr(config, "chunk_size", 900)
    assert pipeline.version_hash("example") != expected


def test_health_and_probes():
    with patch.object(main, "get_connection") as db, patch.object(embedder, "embed_query") as model:
        assert client.get("/health").json() == {"status": "healthy", "message": "RAG API is running"}
        assert client.get("/health/live").json()["status"] == "alive"
        db.assert_not_called()
        model.assert_not_called()
        assert client.get("/health/ready").status_code == 200
        db.side_effect = psycopg.OperationalError(secret)
        res = client.get("/health/ready")
        assert res.status_code == 503 and secret not in res.text
        assert res.json()["checks"] == {"database": "failed", "embedding": "ok", "authentication": "ok"}
        db.side_effect = None
        model.side_effect = RuntimeError(secret)
        res = client.get("/health/ready")
        assert res.status_code == 503 and res.json()["checks"]["embedding"] == "failed"


def test_timeouts_and_retries():
    assert generator.llm.request_timeout == settings.llm_timeout_seconds
    assert generator.llm.max_retries == 0
    assert generator.llm.max_tokens == settings.llm_max_output_tokens
    with patch.object(connection.psycopg, "connect") as connect:
        conn = connection.get_connection()
        assert connect.call_args.kwargs["connect_timeout"] == settings.db_connect_timeout_seconds
        assert conn.execute.call_args.args[1] == (str(settings.db_statement_timeout_ms),)
        conn.execute.side_effect = RuntimeError()
        with pytest.raises(RuntimeError):
            connection.get_connection()
        conn.close.assert_called_once()


request = httpx.Request("POST", "https://example.invalid")


@pytest.mark.parametrize("error,status,code", [
    (connection.PoolBusy(secret), 503, "pool_busy"),
    (psycopg.OperationalError(secret), 503, "database_unavailable"),
    (psycopg.errors.QueryCanceled(secret), 504, "database_timeout"),
    (embedder.EmbeddingError(secret), 503, "embedding_unavailable"),
    (groq.APITimeoutError(request=request), 504, "generation_timeout"),
    (groq.RateLimitError(secret, response=httpx.Response(429, request=request), body=None),
     429, "generation_rate_limit"),
    (groq.APIConnectionError(request=request), 503, "generation_unavailable"),
    (groq.GroqError(secret), 502, "generation_error"),
    (RuntimeError(secret), 500, "internal_error"),
])
def test_service_errors(error, status, code):
    with patch.object(query, "retrieve_documents", side_effect=error):
        res = client.post("/query", json={"question": secret})
    assert res.status_code == status and secret not in res.text
    assert res.json()["request_id"] == res.headers["X-Request-ID"]
    assert res.json()["code"] == code and res.json()["detail"]
    if code == "pool_busy":
        assert res.headers["Retry-After"] == "2"


def test_log_privacy_and_request_ids(capsys):
    with patch.object(observability.logger, "log") as log, patch.object(
        query, "retrieve_documents", return_value=[]
    ) as retrieve, patch.object(query, "generate_answer", return_value=secret):
        first = client.post("/query?private=" + secret, json={"question": secret})
        retrieve.assert_called_with(secret, top_k=settings.retrieval_top_k, owner_sub="123")
        retrieve.side_effect = RuntimeError(secret)
        second = client.post("/query", json={"question": secret})
    assert first.status_code == 200 and second.status_code == 500
    assert first.headers["X-Request-ID"] != second.headers["X-Request-ID"]
    records = [json.loads(call.args[1]) for call in log.call_args_list]
    assert secret not in str(records) and secret not in str(capsys.readouterr())
    stages = {r["event"] for r in records if r["request_id"] == first.headers["X-Request-ID"]}
    assert {"retrieval", "generation", "request"} <= stages
    assert all(r["duration_ms"] >= 0 for r in records if r["event"] == "request")


def test_invalid_upload_cleanup(tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "UPLOAD_DIR", tmp_path)
    db = MagicMock()
    db.__enter__.return_value.cursor.return_value.__enter__.return_value.fetchone.return_value = None
    with patch.object(documents, "get_connection", return_value=db):
        files = {"file": (secret + ".pdf", b"%PDF-not-a-real-file", "application/pdf")}
        res = client.post("/documents/upload", files=files)
        assert res.status_code == 422 and res.json()["code"] == "unreadable_pdf"
        assert secret not in res.text
        monkeypatch.setattr(documents, "MAX_FILE_SIZE", 6)
        assert client.post("/documents/upload", files=files).status_code == 413
        assert not list(tmp_path.iterdir())


def test_invalid_embedding_outputs():
    with patch.object(embedder.model, "embed_query", return_value=[float("nan")] * 384):
        with pytest.raises(embedder.EmbeddingError):
            embedder.embed_query(secret)
    with patch.object(embedder.model, "embed_documents", return_value=[]):
        with pytest.raises(embedder.EmbeddingError):
            embedder.embed_documents([{"text": secret, "metadata": {}}])
