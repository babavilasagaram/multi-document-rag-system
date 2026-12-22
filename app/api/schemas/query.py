from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class SourceReference(BaseModel):
    document_id: int
    version: int
    filename: str
    page: int


class QueryResponse(BaseModel):
    question: str
    answer: str
    sources: list[SourceReference]
