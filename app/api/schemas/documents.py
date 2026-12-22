
from typing import Literal

from pydantic import BaseModel


class DocumentItem(BaseModel):
    document_id: int
    version: int
    filename: str
    chunks: int


class DocumentUploadResponse(DocumentItem):
    status: Literal["STORED", "SKIPPED"]
    message: str


class DocumentListResponse(BaseModel):
    documents: list[DocumentItem]
    total: int
