
import json
import os
import subprocess
from statistics import median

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


def _ocr(page):
    directory = Path(__file__).resolve().parents[2] / ".cache/tessdata"
    if not (directory / "eng.traineddata").is_file():
        raise InvalidPDF("English OCR model unavailable")
    # Bound the long side and raster area even on oversized page formats.
    w, h = page.rect.width, page.rect.height
    dpi = int(min(180, 2600 * 72 / max(w, h), 72 * (4_000_000 / (w * h)) ** .5))
    if dpi < 36:
        raise PDFLimit()
    textpage = page.get_textpage_ocr(language="eng", full=True, dpi=dpi, tessdata=str(directory))
    return page.get_text("text", textpage=textpage, sort=True).strip()


def _tables(page):
    # Only attempt ruled tables. Retain ordinary text if the detector is unsure.
    paths = page.get_drawings()
    horizontal = vertical = 0
    for path in paths:
        for item in path["items"]:
            if item[0] == "re":
                horizontal += 2
                vertical += 2
            elif item[0] == "l":
                horizontal += abs(item[1].y - item[2].y) < 1
                vertical += abs(item[1].x - item[2].x) < 1
    if min(horizontal, vertical) < 3 or len(paths) > 2000:
        return []
    result = []
    try:
        finder = page.find_tables(strategy="lines", use_layout=False, union=False, paths=paths)
        for table in finder.tables:
            rows = [[" ".join((v or "").split()) for v in row] for row in table.extract()]
            if rows and all(len(row) == len(rows[0]) for row in rows):
                keep = [i for i, col in enumerate(zip(*rows)) if any(col)]
                rows = [[row[i] for i in keep] for row in rows]
            if len(rows) < 2 or len(rows[0]) < 2 or not all(rows[0]):
                continue
            if any(len(row) != len(rows[0]) for row in rows):
                continue
            body = [" | ".join(f"{k}: {v}" for k, v in zip(rows[0], row)) for row in rows[1:]]
            result.append((pymupdf.Rect(table.bbox), "\n".join(body)))
    except (ValueError, RuntimeError, IndexError):
        return []
    return result


def _layout(page, raw):
    tables = _tables(page)
    lines = []
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            spans = line["spans"]
            text = "".join(s["text"] for s in spans).strip()
            box = pymupdf.Rect(line["bbox"])
            if text and not any((box.tl + box.br) / 2 in rect for rect, _ in tables):
                lines.append((box, text, max(s["size"] for s in spans)))
    if not lines and not tables:
        return [(raw, {})]
    size = median([s for _, _, s in lines]) if lines else 0
    items = [(box, text, "heading" if size and s >= 1.25 * size and len(text) <= 120
              else "text") for box, text, s in lines]
    items.extend((box, text, "table") for box, text in tables)
    # Spanning items divide the page into independent column bands.
    mid = page.cropbox.width / 2
    ordered, left, right = [], [], []
    columns = False

    def flush():
        nonlocal columns
        if len(left) >= 2 and len(right) >= 2 and left[-1][0].y1 > right[0][0].y0 and right[-1][0].y1 > left[0][0].y0:
            ordered.extend(left + right)
            columns = True
        else:
            ordered.extend(sorted(left + right, key=lambda v: (v[0].y0, v[0].x0)))
        left.clear()
        right.clear()

    for item in sorted(items, key=lambda v: (v[0].y0, v[0].x0)):
        if item[0].x1 <= mid:
            left.append(item)
        elif item[0].x0 >= mid:
            right.append(item)
        else:
            flush()
            ordered.append(item)
    flush()
    if not columns and not tables and not any(kind == "heading" for _, _, kind in ordered):
        return [(raw, {})]
    sections, body, title = [], [], ""
    for _, text, kind in ordered:
        if kind == "heading" and body:
            sections.append(("\n".join(body), title))
            body = []
        if kind == "heading":
            title = text
        body.append(text)
    sections.append(("\n".join(body), title))
    return [(text, {"columns": columns, "tables": len(tables), "heading": heading})
            for text, heading in sections]


def load_pdf(file_path: str, max_pages=500, max_chars=1_000_000, *, structured=True, max_ocr_pages=12):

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
                return _read_pages(pdf, pdf_path.name, max_pages, max_chars, structured, max_ocr_pages)
        with pymupdf.open(pdf_path) as pdf:
            return _read_pages(pdf, pdf_path.name, max_pages, max_chars, structured, max_ocr_pages)
    except (pymupdf.FileDataError, pymupdf.EmptyFileError) as exc:
        raise InvalidPDF("Unreadable PDF") from exc


def _read_pages(pdf, name, max_pages, max_chars, structured, max_ocr_pages):
    if pdf.needs_pass or not pdf.is_pdf:
        raise InvalidPDF("A readable, unlocked PDF is required.")
    if len(pdf) > max_pages:
        raise PDFLimit()
    documents = []
    for page_number, page in enumerate(pdf, start=1):
        raw = page.get_text("text", sort=True) if structured else extract_page_text(page)
        if len(raw) > max_chars:
            raise PDFLimit()
        if not structured:
            parts = [(raw, {})]
        elif len(raw.strip()) < 40 and any(
                pymupdf.Rect(i["bbox"]).get_area() >= page.rect.get_area() * .45
                for i in page.get_image_info()):
            if max_ocr_pages <= 0:
                raise PDFLimit()
            max_ocr_pages -= 1
            scanned = _ocr(page)
            if not scanned:
                raise InvalidPDF("No readable text on scanned page")
            if raw.strip() and raw.strip() not in scanned:
                scanned = raw.strip() + "\n" + scanned
            parts = [(scanned, {"ocr": True})]
        else:
            parts = _layout(page, raw)
        for text, extra in parts:
            max_chars -= len(text)
            if max_chars < 0:
                raise PDFLimit()
            if text.strip():
                documents.append({"text": text, "metadata": {"source": name, "page": page_number, **extra}})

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
    env["OMP_THREAD_LIMIT"] = "1"
    try:
        result = subprocess.run(
            [sys.executable, "-I", __file__, str(path), str(settings.max_pdf_pages),
             str(settings.max_pdf_chars), str(int(settings.structured_ingestion)), str(settings.max_ocr_pages)],
            timeout=settings.pdf_timeout_seconds,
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
        pages = load_pdf(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]),
                         structured=bool(int(sys.argv[4])), max_ocr_pages=int(sys.argv[5]))
        sys.stdout.buffer.write(json.dumps(pages, ensure_ascii=False).encode())
    except (PDFLimit, MemoryError):
        sys.exit(3)
