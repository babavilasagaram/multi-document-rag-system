"""Single-worker queue with durable receipts. PDF bytes stay on the upload volume."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import perf_counter
from uuid import uuid4

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb

from app.database.connection import get_connection

from app.database.vector_store import DocumentConflict, DocumentNotFound, QuotaExceeded
from app.ingestion.loader import InvalidPDF, PDFLimit
from app.observability import capacity, event, uploads, wait

_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf")
_lock = Lock()
_active = {}
capacity.labels('upload_outstanding').set_function(lambda: len(_active))


def _save(key, receipt):
    with get_connection() as db:
        db.execute("UPDATE upload_jobs SET receipt=%s WHERE job_id=%s", (Jsonb(receipt), key))


def _run(key, task, queued):
    wait.labels("upload_queue").observe(perf_counter() - queued)
    try:
        _save(key, {"state": "processing"})
        result = _execute(task)
        uploads.labels(result["state"]).inc()
        _save(key, result)
    except Exception as exc:
        # A later authenticated resume can reconcile the uncommitted receipt.
        event("job_receipt_failed", error_type=type(exc).__name__)
    finally:
        with _lock:
            _active.pop(key, None)


class MissingUpload(Exception):
    pass


def _execute(task):
    try:
        result = {"state": "complete", "result": task().model_dump()}
    except MissingUpload:
        result = {"state": "failed", "code": 409, "reupload": True,
                  "detail": "Temporary PDF unavailable. Check your library, then choose the same PDF to retry."}
    except (PDFLimit, InvalidPDF, DocumentConflict, DocumentNotFound, QuotaExceeded) as exc:
        code, detail = {
            PDFLimit: (413, "PDF exceeds processing limits. Try a smaller file."),
            InvalidPDF: (422, "Cannot read the PDF. Check the text, scan quality and encryption."),
            DocumentConflict: (409, str(exc)),
            DocumentNotFound: (404, "Document not found."),
            QuotaExceeded: (429 if getattr(exc, "retry", None) else 403, str(exc)),
        }[type(exc)]
        result = {"state": "failed", "code": code, "detail": detail}
    except Exception as exc:
        event("ingestion_job_failed", error_type=type(exc).__name__)
        result = {"state": "failed", "code": 500, "detail": "Indexing failed. Refresh your library and retry."}
    return result


def _busy():
    raise HTTPException(429, "Indexing busy. Resume indexing or retry later.",
                        headers={"Retry-After": "10"})


def _start(owner, key, task):
    _active[key] = owner
    try:
        _pool.submit(_run, key, task, perf_counter())
    except RuntimeError:
        del _active[key]
        raise HTTPException(503, "Indexing unavailable.") from None


def _pending(db, owner):
    return db.execute(
        """SELECT job_id, upload_id, filename, document_id, expected_version, content_hash
           FROM upload_jobs WHERE owner_sub=%s AND expires_at>now()
           AND receipt->>'state' IN ('queued','processing')""", (owner,)).fetchone()


def submit(owner, task, metadata):
    key = uuid4().hex
    with _lock:
        if len(_active) >= 4 or owner in _active.values():
            _busy()
        with get_connection() as db:
            db.execute("DELETE FROM upload_jobs WHERE expires_at <= now()")
            if _pending(db, owner):
                _busy()
            db.execute("""INSERT INTO upload_jobs
                (job_id,owner_sub,upload_id,filename,document_id,expected_version,content_hash,receipt)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                       (key, owner, *metadata, Jsonb({"state": "queued"})))
        _start(owner, key, task)
    return JSONResponse({"job_id": key, "state": "queued"}, 202, headers={"Cache-Control": "no-store"})


def resume(owner, factory):
    with _lock:
        with get_connection() as db:
            row = _pending(db, owner)
            if not row:
                latest = db.execute("""SELECT job_id,receipt FROM upload_jobs
                    WHERE owner_sub=%s AND expires_at>now() ORDER BY expires_at DESC LIMIT 1""",
                                    (owner,)).fetchone()
                return {"job_id": latest[0] if latest and latest[1].get("reupload") else None}
        key, *args = row
        if key not in _active:
            if len(_active) >= 4 or owner in _active.values():
                _busy()
            _start(owner, key, factory(*args))
        return {"job_id": key}


def status(owner, key):
    with get_connection() as db:
        row = db.execute("""SELECT receipt FROM upload_jobs WHERE job_id=%s AND owner_sub=%s
                            AND expires_at>now()""", (key, owner)).fetchone()
    if not row:
        raise HTTPException(404, "Job unavailable. Refresh your library before retrying.")
    return JSONResponse(row[0], headers={"Cache-Control": "no-store"})
