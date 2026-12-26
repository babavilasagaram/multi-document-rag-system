
import hashlib
from pathlib import Path
import logging

from app.config import DEFAULT_CHUNKING, settings
from app.observability import event, timed

from app.ingestion.loader import extract_isolated, load_pdf, PDFLimit
from app.ingestion.chunker import chunk_documents
from app.embeddings.embedder import embed_documents
from app.database.vector_store import store_embeddings


PROJECT_ROOT = Path(__file__).resolve().parents[2]
# Keep the existing duplicate key stable across upgrades. Track parser provenance
# on newly created chunks independently of the owner's document identity.
EXTRACTION_VERSION = "v2"

def calculate_file_hash(file_path):
    """Calculate SHA-256 hash of the original PDF."""

    sha256 = hashlib.sha256()

    with open(file_path, "rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            sha256.update(block)

    return sha256.hexdigest()


def version_hash(pdf_hash):
    signature = f"{pdf_hash}:{EXTRACTION_VERSION}"
    if (settings.chunk_size, settings.chunk_overlap) != DEFAULT_CHUNKING:
        signature += f":{settings.chunk_size}:{settings.chunk_overlap}"
    return hashlib.sha256(signature.encode()).hexdigest()


def ingest_pdf(file_path, *, filename=None, document_id=None, expected_version=None, owner_sub=None):
    """Load, chunk, embed and store a PDF idempotently."""

    pdf_path = Path(file_path).resolve()

    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    # Create a stable document source.
    try:
        source = pdf_path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        source = pdf_path.as_posix()

    # Identify the exact PDF version.
    content_hash = version_hash(calculate_file_hash(pdf_path))

    # Load PDF.
    with timed("pdf_extraction"):
        documents = extract_isolated(pdf_path, settings) if filename else load_pdf(
            str(pdf_path), settings.max_pdf_pages, settings.max_pdf_chars,
            structured=settings.structured_ingestion, max_ocr_pages=settings.max_ocr_pages)

    # Preserve the normalized source path.
    for document in documents:
        document["metadata"]["source"] = source
        document["metadata"]["pipeline"] = "structured-v1" if settings.structured_ingestion else "v2"

    # Chunk documents.
    chunks = chunk_documents(documents)
    if len(chunks) > settings.max_pdf_chunks:
        raise PDFLimit()

    # Generate embeddings.
    with timed("document_embedding"):
        embedded_chunks = embed_documents(chunks)

    # Store or replace document.
    options = {}
    if filename is not None:
        options = dict(filename=filename, document_id=document_id, expected_version=expected_version)
    result = store_embeddings(
        embedded_chunks=embedded_chunks,
        source=source,
        content_hash=content_hash,
        owner_sub=owner_sub,
        **options,
    )

    return result

def ingest_directory(directory_path):
    directory = Path(directory_path).resolve()

    if not directory.is_dir():
        raise NotADirectoryError(directory)

    pdf_files = sorted(directory.glob("*.pdf"))

    if not pdf_files:
        raise ValueError("No PDF files found.")

    results = []

    for pdf_file in pdf_files:
        try:
            result = ingest_pdf(pdf_file)
            results.append(result)

        except Exception as e:
            event("directory_ingestion_failed", logging.ERROR, error_type=type(e).__name__)

            results.append({
                "status": "FAILED",
                "source": pdf_file.name,
                "error": str(e)
            })

    return results
