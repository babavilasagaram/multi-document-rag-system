
import json
import os
import subprocess

import pymupdf
import sys
from pathlib import Path


class PDFLimit(ValueError):
    pass


class InvalidPDF(ValueError):
    pass


def extract_page_text(page):

    width = page.rect.width
    height = page.rect.height

    if width / height > 1.2:

        midpoint = width / 2

        left_rect = pymupdf.Rect(
            0, 0, midpoint, height
        )

        right_rect = pymupdf.Rect(
            midpoint, 0, width, height
        )

        left_text = page.get_text(
            "text",
            clip=left_rect,
            sort=True
        ).strip()

        right_text = page.get_text(
            "text",
            clip=right_rect,
            sort=True
        ).strip()

        return "\n\n".join(
            part for part in [left_text, right_text] if part
        )

    return page.get_text("text", sort=True)


def load_pdf(file_path: str, max_pages=500, max_chars=1_000_000):

    pdf_path = Path(file_path)

    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {file_path}")

    if pdf_path.suffix.lower() != ".pdf":
        raise ValueError("Only PDF files are supported")

    try:
        # On Windows a failed native open can retain a file lock through
        # the exception traceback, preventing temporary upload cleanup.
        if sys.platform == "win32":
            with pymupdf.open(stream=pdf_path.read_bytes(), filetype="pdf") as pdf:
                return _read_pages(pdf, pdf_path.name, max_pages, max_chars)
        with pymupdf.open(pdf_path) as pdf:
            return _read_pages(pdf, pdf_path.name, max_pages, max_chars)
    except (pymupdf.FileDataError, pymupdf.EmptyFileError) as exc:
        raise InvalidPDF("Unreadable PDF") from exc


def _read_pages(pdf, name, max_pages, max_chars):
    if pdf.needs_pass or not pdf.is_pdf:
        raise InvalidPDF("A readable, unlocked PDF is required.")
    if len(pdf) > max_pages:
        raise PDFLimit()
    documents = []
    for page_number, page in enumerate(pdf, start=1):
        text = extract_page_text(page)
        max_chars -= len(text)
        if max_chars < 0:
            raise PDFLimit()
        if text.strip():
            documents.append({"text": text, "metadata": {"source": name, "page": page_number}})

    if not documents:
        raise InvalidPDF(
            "No extractable text found. "
            "The PDF may contain scanned images."
        )

    return documents


def extract_isolated(path, settings):
    # A native parser crash or timeout must not take down the API worker.
    env = {k: os.environ[k] for k in ("SystemRoot", "SystemDrive", "ProgramData", "PATH", "TEMP", "TMP")
           if k in os.environ}
    try:
        result = subprocess.run(
            [sys.executable, "-I", __file__, str(path), str(settings.max_pdf_pages),
             str(settings.max_pdf_chars)], timeout=settings.pdf_timeout_seconds,
            env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise PDFLimit() from exc
    if result.returncode == 3:
        raise PDFLimit()
    if result.returncode:
        raise InvalidPDF("Unreadable PDF")
    try:
        return json.loads(result.stdout)
    except ValueError as exc:
        raise InvalidPDF("Invalid parser result") from exc


if __name__ == "__main__":
    if sys.platform == "linux":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (256 * 1024**2, 256 * 1024**2))
    try:
        pages = load_pdf(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))
        sys.stdout.buffer.write(json.dumps(pages, ensure_ascii=False).encode())
    except (PDFLimit, MemoryError):
        sys.exit(3)
