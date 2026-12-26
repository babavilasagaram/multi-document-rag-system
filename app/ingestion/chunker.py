
import re
from langchain_text_splitters import RecursiveCharacterTextSplitter
from app.config import settings


def semantic_sections(text, budget):
    """Spend a bounded number of local MiniLM embeddings on long prose only."""
    if len(text) <= settings.chunk_size or budget < 3 or len(text) > 50_000:
        return [text], budget
    units = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text.strip(), maxsplit=budget)
    if not 3 <= len(units) <= budget or any(len(s) > settings.chunk_size for s in units):
        return [text], budget
    from app.embeddings.embedder import embed_documents
    vectors = embed_documents([{"text": s, "metadata": {}} for s in units])
    sections, current = [], units[0]
    for prev, following, sentence in zip(vectors, vectors[1:], units[1:]):
        similarity = sum(x * y for x, y in zip(prev["embedding"], following["embedding"]))
        if similarity < .30 and len(current) >= settings.chunk_size // 3:
            sections.append(current)
            current = ""
        current = (current + " " + sentence).strip()
    sections.append(current)
    return sections, budget - len(units)


def chunk_documents(documents, *, structured=None):
    if structured is None:
        structured = settings.structured_ingestion

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
        separators=["\n\n", "\n", " ", ""]
    )

    chunks = []
    budget = 320
    for doc in documents:
        text, meta = doc["text"], doc["metadata"]
        heading = meta.get("heading", "") if structured else ""
        prefix = heading + "\n" if heading and len(heading) < settings.chunk_size // 4 else ""
        active = splitter
        if prefix and text.startswith(prefix):
            text = text[len(prefix):]
            limit = settings.chunk_size - len(prefix)
            active = RecursiveCharacterTextSplitter(chunk_size=limit,
                chunk_overlap=min(settings.chunk_overlap, limit // 3), separators=["\n\n", "\n", " ", ""])
        else:
            prefix = ""
        parts = [text]
        if structured and not meta.get("tables"):
            parts, budget = semantic_sections(text, budget)
        for part in parts:
            for piece in active.split_text(part):
                chunks.append({"text": prefix + piece, "metadata": dict(meta)})
    return chunks
