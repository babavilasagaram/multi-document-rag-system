from unittest.mock import patch

import numpy as np
import pytest

from app.embeddings import embedder


def test_initialization_fallback():
    with patch.object(embedder, "direct_onnx", side_effect=ImportError), patch(
        "langchain_huggingface.HuggingFaceEmbeddings"
    ) as torch:
        assert embedder.load_backend("auto", 4) is torch.return_value
        with pytest.raises(ImportError):
            embedder.load_backend("onnx", 4)
        torch.assert_called_once()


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
