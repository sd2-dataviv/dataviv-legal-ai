import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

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
# Between first draft and signature (gap A3). Once signed, `state` (from its dates) says where it stands.
Stage = Literal["drafting", "in_review", "approved", "out_for_signature", "signed"]
ContractType = Literal[
    "nda", "services", "employment", "lease", "supply", "licence", "purchase", "loan", "partnership", "other"
]
EventKind = Literal["registered", "stage", "signed", "renewed", "terminated"]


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
    contract_type: ContractType | None = None
    owner_id: uuid.UUID | None = Field(default=None, description="Who in the firm looks after it")
    department: str | None = Field(default=None, max_length=100)
    counterparty: str | None = Field(default=None, max_length=300, description="The other side, by name")
    amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$", description="e.g. INR")
    signed_on: date | None = None


class ContractCreate(ContractFields):
    title: str = Field(min_length=1, max_length=300)
    document_id: uuid.UUID | None = Field(default=None, description="The contract's document in this matter")
    stage: Stage = Field(
        default="signed", description="A contract still being drafted or negotiated, or signed"
    )
    draft_id: uuid.UUID | None = Field(
        default=None, description="Its draft in this matter: the stage then follows the draft"
    )

    @model_validator(mode="after")
    def _priced(self) -> "ContractCreate":
        if self.amount is not None and not self.currency:
            self.currency = "INR"
        return self


class ContractPatch(ContractFields):
    """Only the fields sent are changed; null clears a field. To record a renewal, use /renew."""

    title: str | None = Field(default=None, min_length=1, max_length=300)
    stage: Stage | None = Field(
        default=None, description="Only for a contract that is not followed through a draft"
    )


class RenewIn(BaseModel):
    expiry_date: date = Field(description="The last day of the new term")
    note: str | None = Field(default=None, max_length=1000)


class EndIn(BaseModel):
    terminated_on: date = Field(description="The day it ends; may be in the future")
    note: str | None = Field(default=None, max_length=1000)


class EventOut(BaseModel):
    kind: EventKind
    on_date: date
    detail: dict[str, object]
    by: Person | None
    created_at: datetime


class ContractText(BaseModel):
    text: str = Field(description="The document's text as read, passage by passage")
    truncated: bool = Field(description="True when the document was longer than what is returned")


class ClauseItem(BaseModel):
    number: str | None = Field(description="As numbered in the document, e.g. 12.3")
    heading: str
    page: int | None
    chunk_id: uuid.UUID | None = Field(description="The passage, for those who may open the document")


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
    stage: Stage
    draft_id: uuid.UUID | None
    contract_type: ContractType | None
    owner: Person | None
    department: str | None
    counterparty: str | None
    client: str = Field(description="The matter's client")
    amount: Decimal | None
    currency: str | None
    signed_on: date | None
    ends_on: date | None = Field(description="Its end date, or an earlier termination")
    days_left: int | None
    evidence: dict[str, Evidence]
    confirmed_by: Person | None
    confirmed_at: datetime | None
    updated_at: datetime
    can_edit: bool
    access: Access
    shared_until: date | None = Field(default=None, description="Shared with you until this day")
    can_open_document: bool = Field(default=False, description="You may open its document")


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
    user_id: uuid.UUID | None = Field(default=None, description="One person (or use user_ids)")
    user_ids: list[uuid.UUID] = Field(
        default_factory=list, max_length=50, description="Several people at once"
    )
    note: str | None = Field(default=None, max_length=1000, description="Why they need it; shown to them")
    expires_on: date | None = Field(default=None, description="Last day they can read it. Default: no end")
    can_open_document: bool = Field(default=False, description="They may open the contract's document too")

    @model_validator(mode="after")
    def _someone(self) -> "ShareIn":
        people = list(dict.fromkeys([*([self.user_id] if self.user_id else []), *self.user_ids]))
        if not people:
            raise ValueError("Choose at least one person")
        self.user_ids, self.user_id = people, None
        return self


class ShareOut(BaseModel):
    user: Person
    email: str
    note: str | None
    shared_by: Person
    created_at: datetime
    expires_on: date | None
    can_open_document: bool
    expired: bool


class ContractDetail(ContractOut):
    deadlines: list[DeadlineOut]
    shares: list[ShareOut] = Field(
        default_factory=list, description="People off the matter who may read it; shown to the matter team"
    )
    events: list[EventOut] = Field(default_factory=list, description="What happened to it, oldest first")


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
    contracts_pending: int = Field(default=0, description="Not signed yet")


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


class BulkScanOut(BaseModel):
    matters: int = Field(description="Matters where reading started")
    documents: int = Field(description="Documents queued to be read")
    busy: int = Field(description="Matters skipped because they are being read already")


class ImportRow(BaseModel):
    row: int
    title: str | None
    status: Literal["added", "skipped", "error"]
    message: str | None = None
    contract_id: uuid.UUID | None = None


class ImportOut(BaseModel):
    added: int
    skipped: int
    errors: int
    rows: list[ImportRow]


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
    contract_id: uuid.UUID | None = Field(
        default=None, description="One contract: its document is read in full"
    )
    thread_id: uuid.UUID | None = Field(
        default=None, description="Carry on a conversation: earlier questions in it are taken into account"
    )
    read_documents: bool = Field(
        default=True, description="Read the contracts' documents too, not only the register's terms"
    )


class AskQuote(BaseModel):
    text: str
    page: int | None
    chunk_id: uuid.UUID | None


class AskSource(BaseModel):
    ref: str = Field(description="As cited in the answer, e.g. S2")
    contract_id: uuid.UUID
    title: str
    matter_id: uuid.UUID
    matter_title: str
    state: State
    expiry_date: date | None
    notice_deadline: date | None
    quotes: list[AskQuote] = Field(
        default_factory=list, description="Passages of its document the answer used"
    )


class AskOut(BaseModel):
    answer: str = Field(description="Plain text; contracts are cited as [S1]")
    sources: list[AskSource] = Field(description="The contracts the answer cites, in order")
    considered: int = Field(description="Contracts the model read")
    total: int = Field(description="Contracts on the register you can open")
    model: str | None
    note: str | None = Field(description="Set when the register was too long to read whole")
    odd_dates: list[date] = Field(description="Dates in the answer that no cited contract holds: check them")
    thread_id: uuid.UUID
    documents_read: int = Field(default=0, description="Contracts whose document passages the model read")


class AskTurn(BaseModel):
    id: uuid.UUID
    question: str
    answer: str
    sources: list[AskSource]
    created_at: datetime


class AskThread(BaseModel):
    thread_id: uuid.UUID
    matter_id: uuid.UUID | None
    contract_id: uuid.UUID | None
    started_at: datetime
    first_question: str
    turns: int
