"""Run with python -m experiments.backend_memory [auto|onnx|torch].

Real loopback Uvicorn, read-only local retrieval, simulated Groq response
and upload persistence. Run once per backend in a fresh process.
"""
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import psutil
import psycopg
import uvicorn
from dotenv import load_dotenv


def report(stage):
    info = psutil.Process().memory_info()
    print(f"{stage}: RSS {info.rss/2**20:.1f} MiB, peak {info.peak_wset/2**20:.1f} MiB,"
          f" torch loaded: {'torch' in sys.modules}", flush=True)


def main():
    load_dotenv()
    os.environ["EMBEDDING_BACKEND"] = sys.argv[1] if len(sys.argv) > 1 else "auto"
    os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on"
    host = psycopg.conninfo.conninfo_to_dict(os.environ["DATABASE_URL"]).get("host")
    if host not in ("127.0.0.1", "localhost"):
        raise RuntimeError("Memory benchmark requires local PostgreSQL")
    from app.api.main import app
    from app.api.routes import documents
    from app.generation import generator
    from app.ingestion import pipeline
    from langchain_core.runnables import RunnableLambda

    def fake_store(embedded_chunks, source, content_hash, **options):
        return {"status": "STORED", "chunks": len(embedded_chunks), "document_id": 1,
                "version": 1, "filename": options["filename"]}

    lookup = MagicMock()
    lookup.__enter__.return_value.cursor.return_value.__enter__.return_value.fetchone.return_value = None
    data = Path(__file__).resolve().parents[1] / "data"
    with (
        socket.socket() as sock,
        tempfile.TemporaryDirectory() as tmp,
        patch.object(documents, "UPLOAD_DIR", Path(tmp)),
        patch.object(documents, "get_connection", return_value=lookup),
        patch.object(pipeline, "store_embeddings", fake_store),
        patch.object(generator, "llm", RunnableLambda(lambda _: "Test [1]")),
    ):
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Server failed to start")
                time.sleep(0.05)
            with httpx.Client(base_url=f"http://127.0.0.1:{sock.getsockname()[1]}",
                              trust_env=False, timeout=180) as client:
                client.get("/health").raise_for_status()
                report("Ready")
                for i in range(5):
                    response = client.post("/query", json={"question": "How does multi-head attention work?"})
                    response.raise_for_status()
                    if not response.json()["sources"]:
                        raise RuntimeError("Expected a cited result")
                    if i in (0, 4):
                        report(f"After {i+1} queries")
                for name in ("NIPS-2017-attention-is-all-you-need-Paper.pdf",
                             "amazon_small_business_report_2023.pdf"):
                    with (data / name).open("rb") as f:
                        response = client.post("/documents/upload", files={"file": (name, f, "application/pdf")})
                    response.raise_for_status()
                    report(f"Upload {response.json()['chunks']} chunks")
        finally:
            server.should_exit = True
            thread.join(timeout=10)


if __name__ == "__main__":
    main()
