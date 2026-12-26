"""Single-process, bounded upload jobs. No PDF bytes or credentials in status records."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from app.database.vector_store import DocumentConflict, DocumentNotFound, QuotaExceeded
from app.ingestion.loader import InvalidPDF, PDFLimit
from app.observability import event

_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf")
_lock = Lock()
_jobs = {}


def _expire():
    for key, job in list(_jobs.items()):
        if job["expires"] <= monotonic():
            del _jobs[key]


def _run(key, task):
    with _lock:
        _jobs[key]["state"] = "processing"
    try:
        result = {"state": "complete", "result": task().model_dump()}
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
    with _lock:
        _jobs[key].update(result, expires=monotonic() + 900)


def submit(owner, task):
    key = uuid4().hex
    with _lock:
        _expire()
        active = [j for j in _jobs.values() if j["state"] in ("queued", "processing")]
        if len(active) >= 4 or any(j["owner"] == owner for j in active):
            raise HTTPException(429, "Indexing busy. Retry later.", headers={"Retry-After": "10"})
        if len(_jobs) >= 256:
            oldest = min(_jobs, key=lambda k: _jobs[k]["expires"])
            del _jobs[oldest]
        _jobs[key] = {"owner": owner, "state": "queued", "expires": float("inf")}
        try:
            _pool.submit(_run, key, task)
        except RuntimeError:
            del _jobs[key]
            raise HTTPException(503, "Indexing unavailable.") from None
    return JSONResponse({"job_id": key, "state": "queued"}, 202, headers={"Cache-Control": "no-store"})


def status(owner, key):
    with _lock:
        _expire()
        job = _jobs.get(key)
        if not job or job["owner"] != owner:
            raise HTTPException(404, "Job unavailable. Refresh your library before retrying.")
        public = {k: v for k, v in job.items() if k not in ("owner", "expires")}
    return JSONResponse(public, headers={"Cache-Control": "no-store"})
