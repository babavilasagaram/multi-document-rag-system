
from langchain_text_splitters import RecursiveCharacterTextSplitter
from app.config import settings


def chunk_documents(documents):

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
        separators=["\n\n", "\n", " ", ""]
    )

    texts = [doc["text"] for doc in documents]
    metadatas = [doc["metadata"] for doc in documents]

    chunks = splitter.create_documents(
        texts,
        metadatas=metadatas
    )

    return [
        {
            "text": chunk.page_content,
            "metadata": chunk.metadata
        }
        for chunk in chunks
    ]
