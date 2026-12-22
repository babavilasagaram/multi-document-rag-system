from importlib.util import find_spec
from unittest.mock import patch

import numpy as np
import pytest

from app.embeddings import embedder


def test_onnx_only_preserves_original_error():
    with patch.object(embedder, "direct_onnx", side_effect=ImportError("missing ONNX")), patch.object(
        embedder, "find_spec", return_value=None
    ):
        with pytest.raises(ImportError, match="missing ONNX"):
            embedder.load_backend("auto", 4)
        with pytest.raises(ImportError):
            embedder.load_backend("onnx", 4)
        with pytest.raises(RuntimeError, match="requirements.txt"):
            embedder.load_backend("torch", 4)


@pytest.mark.skipif(find_spec("langchain_huggingface") is None, reason="ONNX-only install")
def test_real_pytorch_fallback():
    text = "What is multi-head attention?"
    reference = embedder.load_backend("onnx", 4).embed_query(text)
    with patch.object(embedder, "direct_onnx", side_effect=ImportError):
        fallback = embedder.load_backend("auto", 4)
    np.testing.assert_allclose(fallback.embed_query(text), reference, atol=1e-5)


def test_pdf_to_embedding(tmp_path):
    import pymupdf

    from app.ingestion.chunker import chunk_documents
    from app.ingestion.loader import load_pdf

    path = tmp_path / "sample.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Transformers use attention.")
        pdf.save(str(path))

    chunks = chunk_documents(load_pdf(str(path)))
    [result] = embedder.embed_documents(chunks)
    assert result["metadata"] == {"source": path.name, "page": 1}
    assert result["text"] == "Transformers use attention."
    assert len(result["embedding"]) == 384


@pytest.mark.parametrize("backend,size", [("bad", 4), ("auto", 0)])
def test_invalid_settings(backend, size):
    with pytest.raises(ValueError):
        embedder.load_backend(backend, size)


def test_onnx_batch_boundaries_and_metadata():
    model = embedder.load_backend("onnx", 4)
    texts = ["one", "two\nlines", "école", "long input " * 300, "last"]
    chunks = [{"text": text, "metadata": {"page": i}} for i, text in enumerate(texts)]
    with patch.object(embedder, "model", model):
        assert embedder.embed_documents([]) == []
        results = embedder.embed_documents(chunks)
        assert len(results) == len(chunks)
        for result, chunk in zip(results, chunks):
            assert result["metadata"] == chunk["metadata"]
            assert result["text"] == chunk["text"]
            vector = result["embedding"]
            assert len(vector) == 384
            assert np.linalg.norm(vector) == pytest.approx(1.0)
            np.testing.assert_allclose(vector, embedder.embed_query(chunk["text"]), atol=1e-5)
