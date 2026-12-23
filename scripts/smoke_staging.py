"""Run inside a fresh compose.staging.yaml API container. Makes one live Groq query."""
import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import jwt
import pymupdf
import psycopg
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict


def synthetic_pdf(code):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), f"The launch code for Project Marigold is {code}.")
        return pdf.tobytes()


def check(response, status=200):
    if response.status_code != status:
        raise RuntimeError(f"{response.request.url.path}: HTTP {response.status_code}, "
                           f"request ID {response.headers.get('X-Request-ID')}")
    return response.json()


def main():
    db = conninfo_to_dict(os.getenv("DATABASE_URL", ""))
    if (db.get("host"), db.get("dbname"), db.get("user")) != ("db", "rag_staging", "stage"):
        sys.exit("Use only the disposable staging stack.")
    with httpx.Client(base_url="http://127.0.0.1:8080", timeout=100, trust_env=False) as live:
        for path in ("/health", "/health/live", "/health/ready"):
            print(path, check(live.get(path))["status"])
        check(live.get("/documents"), 401)
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        if conn.execute("SELECT count(*) FROM documents").fetchone()[0]:
            sys.exit("Use an empty staging database.")

    # Replace only the key lookup in this test process. The live server never trusts test keys.
    from app.api import auth, main as backend

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    token = jwt.encode(dict(iss="https://accounts.google.com", sub="123456789",
                            aud=auth.settings.google_client_id, iat=now, exp=now + 600),
                       key, algorithm="RS256", headers={"kid": "test"})
    with patch.object(auth.keys, "get_signing_key", return_value=SimpleNamespace(key=key.public_key())), \
            TestClient(backend.app, headers={"Authorization": "Bearer " + token}) as api:
        if check(api.get("/documents"))["total"]:
            sys.exit("Expected an empty staging database. No changes made.")
        question = "What is the launch code for Project Marigold?"
        if check(api.post("/query", json={"question": question}))["sources"]:
            raise RuntimeError("Unexpected evidence before indexing")

        def upload(path, name, data, status=200):
            return check(api.post(path, files={"file": (name, data, "application/pdf")}), status)

        original = synthetic_pdf("ORCHID-313")
        updated = synthetic_pdf("PINE-742")
        first = upload("/documents/upload", "Plan.pdf", original)
        doc_id = first["document_id"]
        duplicate = upload("/documents/upload", "Copy.pdf", original)
        if duplicate["status"] != "SKIPPED" or duplicate["document_id"] != doc_id:
            raise RuntimeError("Duplicate check failed")
        versions = f"/documents/{doc_id}/versions"
        replace = versions + "?expected_version=1"
        upload(replace, "Launch Plan.pdf", updated)
        upload(replace, "Stale.pdf", original, 409)
        history = check(api.get(versions))
        if [item["version"] for item in history] != [2, 1]:
            raise RuntimeError("History check failed")
        if check(api.get("/documents"))["documents"] != history[:1]:
            raise RuntimeError("Current document mismatch")
        print("Empty retrieval, upload, duplicate, revision, conflict and history passed", flush=True)
        result = check(api.post("/query", json={"question": question}))
        # Groq can typeset a code with a regular or non-breaking Unicode hyphen.
        answer = result["answer"].replace("\u2010", "-").replace("\u2011", "-")
        if "PINE-742" not in answer or "ORCHID-313" in answer:
            raise RuntimeError("Unexpected generated answer")
        if result["sources"] != [{"document_id": doc_id, "version": 2, "filename": "Launch Plan.pdf", "page": 1}]:
            raise RuntimeError("Unexpected source attribution")
        print("Live answer and citation verified for version 2, page 1")


if __name__ == "__main__":
    main()
