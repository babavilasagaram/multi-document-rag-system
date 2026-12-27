
from functools import partial
import os
from pathlib import Path, PureWindowsPath
from threading import Lock
from uuid import uuid4

from fastapi import APIRouter, File, Header, HTTPException, Query, UploadFile
from app.api import ingestion_jobs

from app.api.auth import Owner
from app.config import settings
from app.observability import timed, event
from app.database.connection import get_connection
from app.database.vector_store import DocumentConflict, DocumentNotFound, QuotaExceeded, find_duplicate
from app.ingestion.pipeline import (
    ingest_pdf,
    calculate_file_hash,
    version_hash,
)
from app.api.schemas.documents import (
    DocumentUploadResponse,
    DocumentItem,
    DocumentListResponse,
)


MAX_FILE_SIZE = settings.max_upload_size_mb * 1024 * 1024
# PyMuPDF must not process PDFs concurrently in the same process.
pdf_worker = Lock()

router = APIRouter(
    prefix="/documents",
    tags=["Documents"],
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
UPLOAD_DIR = PROJECT_ROOT / "data" / "uploads"


# --------------------------------------------------
# POST /documents/upload
# Upload and ingest a PDF
# --------------------------------------------------

@router.post(
    "/upload",
    response_model=DocumentUploadResponse,
)
def upload_document(owner: Owner, file: UploadFile = File(...), prefer: str = Header("")):
    return process_upload(owner, file, background=prefer == "respond-async")


@router.post("/jobs/resume")
def resume_job(owner: Owner):
    def factory(upload_id, filename, document_id, expected_version, digest):
        path = UPLOAD_DIR / f"{upload_id}.pdf"

        def recover():
            if (path.is_symlink() or not path.is_file()
                    or version_hash(calculate_file_hash(path)) != digest):
                raise ingestion_jobs.MissingUpload()
            return _index(path, filename, document_id, expected_version, owner)

        return recover

    return ingestion_jobs.resume(owner, factory)


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, owner: Owner, file: UploadFile = File(...)):
    with get_connection() as db:
        row = db.execute("""SELECT filename,document_id,expected_version,content_hash
                            FROM upload_jobs WHERE job_id=%s AND owner_sub=%s AND expires_at>now()
                            AND receipt->>'reupload'='true'""", (job_id, owner)).fetchone()
    if not row:
        raise HTTPException(404, "Upload expired or unavailable.")
    filename, document_id, expected_version, digest = row
    return process_upload(owner, file, document_id, expected_version, background=True,
                          original=(filename, digest))


@router.get("/jobs/{job_id}")
def job_status(job_id: str, owner: Owner):
    return ingestion_jobs.status(owner, job_id)


@router.post("/{document_id}/versions", response_model=DocumentUploadResponse)
def upload_version(owner: Owner, document_id: int, file: UploadFile = File(...),
                   expected_version: int = Query(..., ge=1), prefer: str = Header("")):
    return process_upload(owner, file, document_id, expected_version, background=prefer == "respond-async")


def process_upload(owner, file, document_id=None, expected_version=None, *, background=False, original=None):
    filename = PureWindowsPath(file.filename or "").name.strip()

    if Path(filename).suffix.lower() != ".pdf" or any(ord(ch) < 32 for ch in filename):
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are allowed.",
        )

    if file.file.read(5) != b"%PDF-":
        raise HTTPException(
            status_code=400,
            detail="Invalid PDF file.",
        )

    file.file.seek(0)

    file_path = None
    handed_off = False

    try:
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

        stored_filename = f"{uuid4().hex}.pdf"
        candidate = UPLOAD_DIR / stored_filename

        total_size = 0

        # Save the uploaded PDF in chunks.
        with open(candidate, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as destination:
            file_path = candidate

            while True:
                chunk = file.file.read(1024 * 1024)

                if not chunk:
                    break

                total_size += len(chunk)

                if total_size > MAX_FILE_SIZE:
                    raise HTTPException(
                        status_code=413,
                        detail="PDF exceeds the upload size limit.",
                    )

                destination.write(chunk)

        # Calculate the same versioned hash used by ingestion.
        content_hash = version_hash(calculate_file_hash(file_path))
        if original:
            filename, digest = original
            if content_hash != digest:
                raise HTTPException(409, "PDF does not match the interrupted upload. Choose the original file.")

        with get_connection() as conn, conn.cursor() as cursor:
            if document_id is None:
                duplicate = find_duplicate(cursor, content_hash, owner)
                if duplicate:
                    return DocumentUploadResponse(**duplicate, message="This document is already indexed.")
            else:
                cursor.execute("SELECT current_version FROM documents WHERE document_id = %s AND owner_sub = %s AND trashed_at IS NULL",
                               (document_id, owner))
                row = cursor.fetchone()
                if not row:
                    raise DocumentNotFound()
                if row[0] != expected_version:
                    raise DocumentConflict("This document changed. Refresh before uploading again.")

        task = partial(_index, file_path, filename, document_id, expected_version, owner)
        if background:
            metadata = (file_path.stem, filename, document_id, expected_version, content_hash)
            response = ingestion_jobs.submit(owner, task, metadata)
            handed_off = True
            return response
        return task()

    except DocumentNotFound:
        raise HTTPException(status_code=404, detail="Document not found.")
    except DocumentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except QuotaExceeded as exc:
        if exc.retry:
            raise HTTPException(429, str(exc), headers={"Retry-After": str(exc.retry)})
        raise HTTPException(403, str(exc))

    finally:
        # Always remove the temporary PDF after processing.
        if file_path is not None and not handed_off:
            file_path.unlink(missing_ok=True)


def _index(file_path, filename, document_id, expected_version, owner):
    try:
        with pdf_worker, timed("ingestion"):
            result = ingest_pdf(file_path, filename=filename, document_id=document_id,
                                expected_version=expected_version, owner_sub=owner)
        event("document_processed", chunks=result["chunks"], status=result["status"])
        message = ("This document is already indexed." if result["status"] == "SKIPPED"
                   else f"{filename} indexed as version {result['version']}.")
        if result.get("restored_name"):
            message = f"Filename restored to {filename}. Existing chunks were kept."
        return DocumentUploadResponse(**result, message=message)
    finally:
        file_path.unlink(missing_ok=True)


# --------------------------------------------------
# GET /documents
# Retrieve all indexed documents
# --------------------------------------------------

@router.get(
    "",
    response_model=DocumentListResponse,
)
def list_documents(owner: Owner, trash: bool = False,
                   limit: int | None = Query(None, ge=1, le=100), offset: int = Query(0, ge=0, le=1000000)):

    with get_connection() as conn:
        with conn.cursor() as cursor:

            cursor.execute(
                """
                SELECT
                    d.document_id, d.current_version, v.original_filename,
                    (SELECT count(*) FROM document_chunks c
                     WHERE (c.document_id,c.version)=(d.document_id,d.current_version)) AS chunks
                FROM documents d
                JOIN document_versions v
                    ON (v.document_id, v.version) = (d.document_id, d.current_version)
                WHERE d.owner_sub = %s AND (d.trashed_at IS NOT NULL) = %s
                ORDER BY d.updated_at DESC, d.document_id DESC
                LIMIT %s OFFSET %s;
                """, (owner, trash, limit, offset)
            )

            rows = cursor.fetchall()
            total = len(rows)
            if limit is not None or offset:
                cursor.execute("""SELECT count(*) FROM documents
                                  WHERE owner_sub=%s AND (trashed_at IS NOT NULL)=%s""", (owner, trash))
                total = cursor.fetchone()[0]

    documents = [
        DocumentItem(
            document_id=doc_id, version=version, filename=filename,
            chunks=chunks,
        )
        for doc_id, version, filename, chunks in rows
    ]

    return DocumentListResponse(
        documents=documents,
        total=total,
    )


@router.get("/{document_id}/versions", response_model=list[DocumentItem])
def list_versions(document_id: int, owner: Owner):
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT v.version, v.original_filename, count(c.id)
               FROM document_versions v LEFT JOIN document_chunks c USING (document_id, version)
               JOIN documents d ON d.document_id = v.document_id
               WHERE v.document_id = %s AND d.owner_sub = %s AND d.trashed_at IS NULL
               GROUP BY v.version, v.original_filename ORDER BY v.version DESC""",
            (document_id, owner),
        ).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="Document not found.")
    return [DocumentItem(document_id=document_id, version=v, filename=name, chunks=count)
            for v, name, count in rows]


@router.put("/{document_id}/trash")
def set_trash(document_id: int, owner: Owner, trashed: bool, expected_version: int = Query(..., ge=1)):
    with get_connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (owner,))
        row = db.execute(
            """SELECT current_version FROM documents WHERE document_id = %s AND owner_sub = %s
               AND NOT EXISTS (SELECT FROM closed_workspaces WHERE owner_sub = %s) FOR UPDATE""",
            (document_id, owner, owner),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Document not found.")
        if row[0] != expected_version:
            raise HTTPException(409, "Document changed. Refresh and try again.")
        db.execute("""UPDATE documents SET trashed_at = CASE WHEN %s THEN coalesce(trashed_at, now()) END
                      WHERE document_id = %s AND owner_sub = %s""", (trashed, document_id, owner))
    return {"trashed": trashed}
