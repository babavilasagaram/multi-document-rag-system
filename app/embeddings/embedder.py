import logging
import os
from importlib.util import find_spec

from dotenv import load_dotenv

from .onnx_backend import MODEL, REVISION, direct_onnx

load_dotenv()
logger = logging.getLogger(__name__)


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
            logger.warning("ONNX initialization failed (%s), using PyTorch", type(exc).__name__)

    if find_spec("langchain_huggingface") is None:
        raise RuntimeError("PyTorch fallback requires pip install -r requirements.txt")
    from langchain_huggingface import HuggingFaceEmbeddings

    return HuggingFaceEmbeddings(
        model_name=MODEL,
        model_kwargs={"device": "cpu", "revision": REVISION},
        encode_kwargs={"normalize_embeddings": True, "batch_size": batch_size},
    )


model = load_backend(
    os.getenv("EMBEDDING_BACKEND", "auto").strip().lower(),
    int(os.getenv("EMBEDDING_BATCH_SIZE", "4")),
)


def embed_documents(chunks):

    texts = [chunk["text"] for chunk in chunks]

    vectors = model.embed_documents(texts)

    embedded_chunks = []

    for chunk, vector in zip(chunks, vectors):

        embedded_chunks.append({
            "text": chunk["text"],
            "metadata": chunk["metadata"],
            "embedding": vector
        })

    return embedded_chunks


def embed_query(query):

    return model.embed_query(query)
