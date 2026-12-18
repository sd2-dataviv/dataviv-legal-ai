import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.modules.contracts.dates import State

Renewal = Literal["auto", "option", "none"]
NoticeUnit = Literal["days", "months"]
Kind = Literal[
    "expiry", "renewal_notice", "payment", "obligation", "hearing", "filing", "reply", "limitation", "other"
]
PersonKind = Literal["payment", "obligation", "hearing", "filing", "reply", "limitation", "other"]
Status = Literal["open", "done", "dismissed"]
Urgency = Literal["overdue", "soon", "later", "closed"]
# edit/read: on the matter; firm_admin: a firm admin off the matter; shared: shared with you alone (both read only,
# and neither opens the matter's documents)
Access = Literal["edit", "read", "firm_admin", "shared"]


class Person(BaseModel):
    id: uuid.UUID
    name: str


class ContractFields(BaseModel):
    parties: str | None = Field(default=None, max_length=2000)
    value: str | None = Field(
        default=None, max_length=500, description="As written, e.g. Rs. 2,40,000 a month"
    )
    effective_date: date | None = None
    expiry_date: date | None = Field(default=None, description="Last day of the current term")
    term: str | None = Field(default=None, max_length=500)
    renewal: Renewal | None = None
    notice_count: int | None = Field(default=None, ge=1, le=1000)
    notice_unit: NoticeUnit | None = None
    terminated_on: date | None = None
    notes: str | None = Field(default=None, max_length=10_000)


class ContractCreate(ContractFields):
    title: str = Field(min_length=1, max_length=300)
    document_id: uuid.UUID | None = Field(default=None, description="The contract's document in this matter")


class ContractPatch(ContractFields):
    """Only the fields sent are changed; null clears a field. To record a renewal, set the new expiry_date."""

    title: str | None = Field(default=None, min_length=1, max_length=300)


class Evidence(BaseModel):
    quote: str | None = None
    chunk_id: uuid.UUID | None = None
    page_from: int | None = None
    page_to: int | None = None
    verified: bool | None = None
    flag: str | None = None
    edited: bool = Field(default=False, description="A person typed this value; the model never changes it")
    conflict: str | None = Field(
        default=None, description="What a later reading of the document says instead"
    )


class ContractOut(BaseModel):
    id: uuid.UUID
    matter_id: uuid.UUID
    matter_title: str
    document_id: uuid.UUID | None
    document_title: str | None
    title: str
    parties: str | None
    value: str | None
    effective_date: date | None
    expiry_date: date | None
    term: str | None
    renewal: Renewal | None
    notice_count: int | None
    notice_unit: NoticeUnit | None
    notice_deadline: date | None = Field(description="Last day to give notice; worked out from the two above")
    terminated_on: date | None
    notes: str | None
    state: State
    days_left: int | None
    evidence: dict[str, Evidence]
    confirmed_by: Person | None
    confirmed_at: datetime | None
    updated_at: datetime
    can_edit: bool
    access: Access


class DeadlineCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    kind: PersonKind = "other"
    due_date: date
    remind_days: int | None = Field(default=None, ge=0, le=365, description="Default depends on the kind")
    notes: str | None = Field(default=None, max_length=10_000)
    assigned_to: uuid.UUID | None = None
    contract_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None


class DeadlinePatch(BaseModel):
    """Only the fields sent are changed; null clears notes and assigned_to."""

    title: str | None = Field(default=None, min_length=1, max_length=300)
    kind: PersonKind | None = None
    due_date: date | None = None
    remind_days: int | None = Field(default=None, ge=0, le=365)
    notes: str | None = Field(default=None, max_length=10_000)
    assigned_to: uuid.UUID | None = None
    status: Status | None = None
    confirmed: Literal[True] | None = Field(default=None, description="Checked against the document")


class DeadlineOut(BaseModel):
    id: uuid.UUID
    matter_id: uuid.UUID
    matter_title: str
    contract_id: uuid.UUID | None
    contract_title: str | None
    document_id: uuid.UUID | None
    document_title: str | None
    kind: Kind
    title: str
    due_date: date
    days_left: int
    urgency: Urgency
    remind_days: int
    notes: str | None
    source: Literal["person", "document", "contract"]
    status: Status
    assigned_to: Person | None
    quote: str | None
    chunk_id: uuid.UUID | None
    page_from: int | None
    page_to: int | None
    verified: bool | None
    flag: str | None
    confirmed_by: Person | None
    closed_by: Person | None
    closed_at: datetime | None
    can_edit: bool


class ShareIn(BaseModel):
    user_id: uuid.UUID
    note: str | None = Field(default=None, max_length=1000, description="Why they need it; shown to them")


class ShareOut(BaseModel):
    user: Person
    email: str
    note: str | None
    shared_by: Person
    created_at: datetime


class ContractDetail(ContractOut):
    deadlines: list[DeadlineOut]
    shares: list[ShareOut] = Field(
        default_factory=list, description="People off the matter who may read it; shown to the matter team"
    )


class Summary(BaseModel):
    """Open deadlines, and contracts near their end, across the matters in view."""

    today: date
    overdue: int
    next_7: int
    next_30: int
    to_check: int
    mine: int
    contracts: int
    contracts_expiring: int


class ScanIn(BaseModel):
    document_ids: list[uuid.UUID] | None = Field(
        default=None,
        min_length=1,
        max_length=1000,
        description="Default: every indexed document not read yet",
    )
    as_contracts: bool | None = Field(
        default=None,
        description="Register each document as a contract. Default: only those classified as agreements",
    )


class ScanProblem(BaseModel):
    document_id: uuid.UUID
    title: str
    status: Literal["empty", "failed", "done"]
    note: str


class ScanJob(BaseModel):
    id: uuid.UUID
    status: str
    done: int
    total: int
    progress: int
    current_step: str | None
    error: str | None


class ScanStatus(BaseModel):
    unread: int = Field(description="Indexed documents whose current version has not been read for dates")
    read: int
    job: ScanJob | None
    problems: list[ScanProblem]
    can_edit: bool


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    matter_id: uuid.UUID | None = Field(
        default=None, description="One matter. Default: every matter you can open"
    )


class AskSource(BaseModel):
    ref: str = Field(description="As cited in the answer, e.g. S2")
    contract_id: uuid.UUID
    title: str
    matter_id: uuid.UUID
    matter_title: str
    state: State
    expiry_date: date | None
    notice_deadline: date | None


class AskOut(BaseModel):
    answer: str = Field(description="Plain text; contracts are cited as [S1]")
    sources: list[AskSource] = Field(description="The contracts the answer cites, in order")
    considered: int = Field(description="Contracts the model read")
    total: int = Field(description="Contracts on the register you can open")
    model: str | None
    note: str | None = Field(description="Set when the register was too long to read whole")
    odd_dates: list[date] = Field(description="Dates in the answer that no cited contract holds: check them")
