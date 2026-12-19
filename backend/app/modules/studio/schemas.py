import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class FieldOut(BaseModel):
    key: str
    label: str
    hint: str
    required: bool
    long: bool


class TemplateOut(BaseModel):
    key: str
    category: str
    name: str
    description: str
    fields: list[FieldOut]


class GenerateRequest(BaseModel):
    template: str = Field(min_length=1, max_length=40)
    title: str | None = Field(default=None, max_length=300)
    inputs: dict[str, str] = Field(
        default_factory=dict, description="Answers to the template's fields, by key"
    )
    instructions: str = Field(default="", max_length=8000, description="Anything else the document must do")
    model: str | None = Field(default=None, max_length=200)
    matter_id: uuid.UUID | None = Field(
        default=None,
        description="File it under a matter: then the matter's members see it (walls apply). "
        "Without one, only you and the people you share it with see it.",
    )

    @field_validator("inputs")
    @classmethod
    def _small(cls, v: dict[str, str]) -> dict[str, str]:
        if len(v) > 30:
            raise ValueError("at most 30 fields")
        for k, text in v.items():
            if len(k) > 40 or len(text) > 6000:
                raise ValueError(f"field {k[:40]!r} is too long (6,000 characters at most)")
        return v


class ReviseRequest(BaseModel):
    instructions: str = Field(min_length=1, max_length=8000, description="What to change")
    model: str | None = Field(default=None, max_length=200)


class DocumentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    content: str | None = Field(default=None, max_length=200_000)
    base_version: int | None = Field(
        default=None,
        ge=1,
        description="The edit_version you started editing from. If someone saved since, the answer is 409 "
        "with who saved and when (unless `force`).",
    )
    force: bool = Field(default=False, description="Save on top even if someone saved a newer edit")
    matter_id: uuid.UUID | None = Field(
        default=None, description="Move the document (all versions) into this matter, or null to take it out"
    )


class RestoreRequest(BaseModel):
    base_version: int | None = Field(default=None, ge=1, description="The edit_version you are looking at")
    force: bool = False


ShareAccess = Literal["view", "edit"]


class ShareIn(BaseModel):
    access: ShareAccess = "edit"


class Person(BaseModel):
    id: uuid.UUID
    name: str


class DocumentOut(BaseModel):
    id: uuid.UUID
    family_id: uuid.UUID
    parent_id: uuid.UUID | None
    template: str
    template_name: str
    category: str
    title: str
    summary: str
    status: str
    error: str | None
    model: str | None
    created_by: Person
    created_at: datetime
    updated_at: datetime
    versions: int = 1
    matter_id: uuid.UUID | None = None
    matter_title: str | None = None
    owner: Person | None = None
    shared: bool = Field(default=False, description="Shared with someone (documents without a matter)")
    edit_version: int = 1
    edited_by: Person | None = None
    edited_at: datetime | None = None
    can_edit: bool = False
    can_manage: bool = Field(default=False, description="May delete, share or move it")


class RevisionOut(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    instructions: str
    status: str
    created_by: Person
    created_at: datetime


class DocumentDetail(DocumentOut):
    inputs: dict[str, str]
    instructions: str
    content: str
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int | None
    cost_usd: Decimal | None
    revisions: list[RevisionOut]


class ShareOut(BaseModel):
    user: Person
    access: ShareAccess
    created_at: datetime


class SaveOut(BaseModel):
    """One saved state of a version's text."""

    version_no: int
    title: str
    chars: int
    note: str
    saved_by: Person
    saved_at: datetime
    current: bool


class SaveDetail(SaveOut):
    content: str
