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
    draft_id: uuid.UUID
    playbook_id: uuid.UUID
    playbook_name: str
    playbook_version: int
    side: str
    clauses: list[CheckRow]
    counts: dict[Position, int]
    model: str
    checked_chars: int = Field(description="How much of the draft was read")
    truncated: bool
