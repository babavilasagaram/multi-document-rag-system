import pymupdf
import pytest

from app.config import settings
from app.ingestion.chunker import chunk_documents
from app.ingestion.loader import InvalidPDF, PDFLimit, extract_isolated, load_pdf
from app.ingestion.ocr_data import TARGET, DIGEST
from evaluation.ingestion import fixtures


def test_mixed_scan_limit_and_ocr(tmp_path):
    import hashlib
    assert hashlib.sha256(TARGET.read_bytes()).hexdigest() == DIGEST
    path = tmp_path / "mixed.pdf"
    fixtures(path)
    with pytest.raises(PDFLimit):
        extract_isolated(path, settings.model_copy(update={"max_ocr_pages": 0}))
    with pytest.raises(PDFLimit):
        extract_isolated(path, settings.model_copy(update={"max_pdf_chars": 10}))
    with pymupdf.open(path) as doc:
        doc.select([0])
        scan = tmp_path / "scan.pdf"
        doc.save(scan)
    with pytest.raises(InvalidPDF):
        load_pdf(scan, structured=False)
    pages = extract_isolated(scan, settings)
    assert len(pages) == 1 and pages[0]["metadata"]["ocr"]
    assert "Orchid" in pages[0]["text"] and "32" in pages[0]["text"]


def test_layout_chunk_boundaries_and_page_attribution(tmp_path):
    path = tmp_path / "manual.pdf"
    fixtures(path)
    with pymupdf.open(path) as pdf:
        pdf.select([1, 2, 3, 4, 5])
        small = tmp_path / "small.pdf"
        pdf.save(small)
    pages = load_pdf(small)
    chunks = chunk_documents(pages)
    assert all(len(c["text"]) <= settings.chunk_size and c["metadata"]["source"] == small.name for c in chunks)
    table = chunks[0]
    assert "Station: Orchid | Batteries: 32" in table["text"]
    assert table["text"].count("Orchid") == 1
    assert table["metadata"]["tables"] == 1
    assert chunks[1]["metadata"]["columns"]
    assert "North office\nDispatch" in chunks[1]["text"]
    section = [c for c in chunks if c["metadata"].get("heading") == "Orchid storage"]
    assert len(section) > 1 and all(c["text"].startswith("Orchid storage") for c in section)
    assert all("Visitor rules" not in c["text"] and c["metadata"]["page"] == 3 for c in section)
    assert any("bakery" in c["text"] and "railway" not in c["text"] for c in chunks)
    assert "Orchid solar output is 32 watts" in chunks[-1]["text"]


def test_unstructured_rollback(tmp_path):
    file = tmp_path / "text.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((30, 30), "Ordinary selectable text")
        doc.save(file)
    before = extract_isolated(file, settings.model_copy(update={"structured_ingestion": False}))
    after = extract_isolated(file, settings)
    assert chunk_documents(before, structured=False) == chunk_documents(after)
