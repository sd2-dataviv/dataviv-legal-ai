import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Position = Literal["preferred", "fallback", "unacceptable", "missing"]


class Person(BaseModel):
    id: uuid.UUID
    name: str


class ClauseIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=60, description="e.g. Dispute resolution")
    body: str = Field(
        min_length=1, max_length=20_000, description="The clause text; [placeholders] in brackets"
    )
    guidance: str | None = Field(
        default=None, max_length=5000, description="When to use it, what to watch for"
    )


class ClausePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = Field(default=None, min_length=1, max_length=60)
    body: str | None = Field(default=None, min_length=1, max_length=20_000)
    guidance: str | None = Field(default=None, max_length=5000)


class ClauseOut(BaseModel):
    id: uuid.UUID
    title: str
    category: str
    body: str
    guidance: str | None
    updated_by: Person
    updated_at: datetime
    can_edit: bool


class CheckIn(BaseModel):
    playbook_id: uuid.UUID
    side: str = Field(default="client", max_length=60, description="Whom we act for, e.g. buyer or lessee")


class TextCheckIn(CheckIn):
    """Check any text against a playbook: a studio document, a contract, pasted wording (gap C8)."""

    text: str = Field(
        min_length=1, max_length=400_000, description="The text to check, e.g. the editor's content"
    )
    studio_document_id: uuid.UUID | None = Field(
        default=None, description="The studio document the text comes from; checked for access and audited"
    )
    label: str | None = Field(
        default=None, max_length=200, description="What was checked, for the audit trail"
    )


class PlaybookBrief(BaseModel):
    id: uuid.UUID
    name: str
    contract_type: str
    description: str | None
    clauses: int
    version: int


class CheckRow(BaseModel):
    key: str
    title: str
    position: Position
    quote: str | None = Field(description="The draft's own words on the point")
    quote_found: bool | None = Field(
        description="False when those words are not in the draft: do not rely on it"
    )
    reason: str
    preferred: str
    suggested_wording: str


class CheckOut(BaseModel):
    draft_id: uuid.UUID | None = Field(default=None, description="Set when a matter draft was checked")
    studio_document_id: uuid.UUID | None = None
    playbook_id: uuid.UUID
    playbook_name: str
    playbook_version: int
    side: str
    clauses: list[CheckRow]
    counts: dict[Position, int]
    model: str
    checked_chars: int = Field(description="How much of the draft was read")
    truncated: bool
