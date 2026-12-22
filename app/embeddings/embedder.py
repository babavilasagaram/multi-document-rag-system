import logging
import math
from importlib.util import find_spec

from app.config import settings
from app.observability import event

from .onnx_backend import MODEL, REVISION, direct_onnx


class EmbeddingError(Exception):
    pass


class OnnxEmbeddings:
    def __init__(self, batch_size):
        self.encode = direct_onnx(batch_size)

    def embed_documents(self, texts):
        return self.encode(texts)

    def embed_query(self, query):
        return self.encode([query])[0]


def load_backend(backend, batch_size):
    if backend not in {"auto", "onnx", "torch"} or batch_size < 1:
        raise ValueError("Expected auto, onnx or torch and a positive EMBEDDING_BATCH_SIZE")
    if backend != "torch":
        try:
            return OnnxEmbeddings(batch_size)
        except Exception as exc:
            if backend == "onnx" or find_spec("langchain_huggingface") is None:
                raise
            event("embedding_fallback", logging.WARNING, error_type=type(exc).__name__, backend="torch")

    if find_spec("langchain_huggingface") is None:
        raise RuntimeError("PyTorch fallback requires pip install -r requirements.txt")
    from langchain_huggingface import HuggingFaceEmbeddings

    return HuggingFaceEmbeddings(
        model_name=MODEL,
        model_kwargs={"device": "cpu", "revision": REVISION},
        encode_kwargs={"normalize_embeddings": True, "batch_size": batch_size},
    )


model = load_backend(settings.embedding_backend, settings.embedding_batch_size)
backend = "onnx" if isinstance(model, OnnxEmbeddings) else "torch"
event("embedding_loaded", backend=backend)


def valid_vector(vector):
    return len(vector) == 384 and all(map(math.isfinite, vector)) and any(vector)


def embed_documents(chunks):

    texts = [chunk["text"] for chunk in chunks]

    if not texts:
        return []
    try:
        vectors = model.embed_documents(texts)
        if len(vectors) != len(texts) or not all(map(valid_vector, vectors)):
            raise ValueError("Invalid embedding output")
    except Exception as exc:
        raise EmbeddingError() from exc

    embedded_chunks = []

    for chunk, vector in zip(chunks, vectors):

        embedded_chunks.append({
            "text": chunk["text"],
            "metadata": chunk["metadata"],
            "embedding": vector
        })

    return embedded_chunks


def embed_query(query):

    try:
        vector = model.embed_query(query)
        if not valid_vector(vector):
            raise ValueError("Invalid embedding output")
        return vector
    except Exception as exc:
        raise EmbeddingError() from exc
