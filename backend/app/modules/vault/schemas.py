import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

UploadStatus = Literal["queued", "new_version", "duplicate", "rejected"]


class UploadedFile(BaseModel):
    filename: str
    status: UploadStatus
    document_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    version_no: int | None = None
    reason: str | None = None


class UploadResult(BaseModel):
    job_id: uuid.UUID | None
    files: list[UploadedFile]


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    matter_id: uuid.UUID
    title: str
    doc_type: str
    status: str
    page_count: int | None
    ocr_pending_pages: list[int]
    error: str | None
    current_version_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    doc_type_source: str = Field(
        default="auto", description="manual = a person set the type; reading the document again keeps it"
    )
    doc_type_set_at: datetime | None = None
    ocr_ready: bool = Field(
        default=False, description="A text reader (OCR) is set up, so scanned pages can be read again"
    )


class DocTypeIn(BaseModel):
    doc_type: str = Field(min_length=1, max_length=40, description="One of the document types")


class ReprocessOut(BaseModel):
    job_id: uuid.UUID


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version_no: int
    original_filename: str
    mime: str
    size_bytes: int
    sha256: str
    created_at: datetime


class DocumentDetail(DocumentOut):
    versions: list[VersionOut]
    chunk_count: int
    semantic_chunks: int | None = Field(
        default=None, description="Passages findable by meaning; null when semantic search is off"
    )


class ChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    version_id: uuid.UUID
    ordinal: int
    section_path: str | None
    page_from: int
    page_to: int
    char_start: int
    char_end: int
    text: str
    ocr_confidence: float | None


SearchMode = Literal["hybrid", "keyword", "semantic"]
Match = Literal["keyword", "semantic", "both"]


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    matter_ids: list[uuid.UUID] | None = None
    doc_types: list[str] | None = None
    limit: int = Field(default=10, ge=1, le=50)
    mode: SearchMode = Field(
        default="hybrid",
        description="hybrid = words and meaning (default); keyword = exact words only; semantic = meaning only. "
        "Without semantic search configured, every mode returns keyword matches.",
    )


class SearchHit(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    matter_id: uuid.UUID
    doc_type: str
    section_path: str | None
    page_from: int
    page_to: int
    snippet: str
    score: float = Field(description="Ranking score; compare hits within one response only")
    match: Match = "keyword"
    similarity: float | None = Field(
        default=None, description="Cosine similarity to the query, if found by meaning"
    )


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode = "keyword"  # what actually ran
    notice: str | None = None
    hits: list[SearchHit]


class SearchStatus(BaseModel):
    enabled: bool
    embeddings_backend: str
    vector_store: str
    model: str | None
    collection: str | None
    reachable: bool | None
    vectors: int | None = Field(description="Passages of your firm in the vector store")
    pending_passages: int | None = Field(description="Passages of your firm not yet embedded with this model")
    error: str | None
