
import logging
import os
from pathlib import Path, PureWindowsPath
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Query, UploadFile

from app.database.connection import get_connection
from app.database.vector_store import DocumentConflict, DocumentNotFound, find_duplicate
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


logger = logging.getLogger(__name__)

MAX_FILE_SIZE = int(
    os.getenv("MAX_UPLOAD_SIZE_MB", "20")
) * 1024 * 1024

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
def upload_document(file: UploadFile = File(...)):
    return process_upload(file)


@router.post("/{document_id}/versions", response_model=DocumentUploadResponse)
def upload_version(document_id: int, file: UploadFile = File(...),
                   expected_version: int = Query(..., ge=1)):
    return process_upload(file, document_id, expected_version)


def process_upload(file, document_id=None, expected_version=None):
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

    try:
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

        stored_filename = f"{uuid4().hex}.pdf"
        file_path = UPLOAD_DIR / stored_filename

        total_size = 0

        # Save the uploaded PDF in chunks.
        with file_path.open("wb") as destination:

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

        with get_connection() as conn, conn.cursor() as cursor:
            if document_id is None:
                duplicate = find_duplicate(cursor, content_hash)
                if duplicate:
                    return DocumentUploadResponse(**duplicate, message="This document is already indexed.")
            else:
                cursor.execute("SELECT current_version FROM documents WHERE document_id = %s",
                               (document_id,))
                row = cursor.fetchone()
                if not row:
                    raise DocumentNotFound()
                if row[0] != expected_version:
                    raise DocumentConflict("This document changed. Refresh before uploading again.")

        result = ingest_pdf(file_path, filename=filename, document_id=document_id,
                            expected_version=expected_version)
        message = ("This document is already indexed." if result["status"] == "SKIPPED"
                   else f"{filename} indexed as version {result['version']}.")
        if result.get("restored_name"):
            message = f"Filename restored to {filename}. Existing chunks were kept."
        return DocumentUploadResponse(**result, message=message)

    except DocumentNotFound:
        raise HTTPException(status_code=404, detail="Document not found.")
    except DocumentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except HTTPException:
        raise

    except Exception:
        logger.exception("Document upload or ingestion failed.")

        raise HTTPException(
            status_code=500,
            detail="Document ingestion failed.",
        )

    finally:
        # Always remove the temporary PDF after processing.
        if file_path is not None:
            file_path.unlink(missing_ok=True)


# --------------------------------------------------
# GET /documents
# Retrieve all indexed documents
# --------------------------------------------------

@router.get(
    "",
    response_model=DocumentListResponse,
)
def list_documents():

    try:
        with get_connection() as conn:
            with conn.cursor() as cursor:

                cursor.execute(
                    """
                    SELECT
                        d.document_id, d.current_version, v.original_filename,
                        COUNT(c.id) AS chunks
                    FROM documents d
                    JOIN document_versions v
                        ON (v.document_id, v.version) = (d.document_id, d.current_version)
                    LEFT JOIN document_chunks c
                        ON (c.document_id, c.version) = (d.document_id, d.current_version)
                    GROUP BY
                        d.document_id,
                        d.current_version, v.original_filename,
                        d.updated_at
                    ORDER BY d.updated_at DESC;
                    """
                )

                rows = cursor.fetchall()

        documents = [
            DocumentItem(
                document_id=doc_id, version=version, filename=filename,
                chunks=chunks,
            )
            for doc_id, version, filename, chunks in rows
        ]

        return DocumentListResponse(
            documents=documents,
            total=len(documents),
        )

    except Exception:
        logger.exception("Failed to retrieve documents.")

        raise HTTPException(
            status_code=500,
            detail="Could not retrieve documents.",
        )


@router.get("/{document_id}/versions", response_model=list[DocumentItem])
def list_versions(document_id: int):
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT v.version, v.original_filename, count(c.id)
               FROM document_versions v LEFT JOIN document_chunks c USING (document_id, version)
               WHERE v.document_id = %s
               GROUP BY v.version, v.original_filename ORDER BY v.version DESC""",
            (document_id,),
        ).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="Document not found.")
    return [DocumentItem(document_id=document_id, version=v, filename=name, chunks=count)
            for v, name, count in rows]
