from fastapi import APIRouter, HTTPException
from app.api.auth import Owner
from app.config import settings
from app.observability import timed, event

from app.retrieval.quality import retrieve_documents
from app.generation.generator import generate_answer

from app.api.schemas.query import (
    QueryRequest,
    QueryResponse,
    SourceReference
)


router = APIRouter(tags=["Query"])


@router.post("/query", response_model=QueryResponse)
def query_documents(request: QueryRequest, owner: Owner):

    question = request.question.strip()

    if not question:
        raise HTTPException(
            status_code=400,
            detail="Question cannot be empty."
        )

    # 1. Retrieve relevant document chunks.
    with timed("retrieval"):
        retrieved_chunks = retrieve_documents(question, top_k=settings.retrieval_top_k, owner_sub=owner)

    # 2. Generate an answer using the existing RAG generator.
    cited = []
    with timed("generation"):
        answer = generate_answer(question, retrieved_chunks, cited_sources=cited, owner_sub=owner)
    event("query_result", chunks=len(retrieved_chunks), citations=len(cited))

    return build_response(question, answer, cited)


def build_response(question, answer, cited):
    sources = []
    seen_sources = set()

    for item in cited:
        source_key = (item["document_id"], item["version"], item["page"])

        if source_key not in seen_sources:
            sources.append(
                SourceReference(
                    document_id=item["document_id"], version=item["version"],
                    filename=item["source"], page=item["page"]
                )
            )
            seen_sources.add(source_key)

    # 4. Return the frontend-compatible response.
    return QueryResponse(
        question=question,
        answer=answer,
        sources=sources
    )
