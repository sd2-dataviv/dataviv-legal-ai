import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

Kind = Literal["notice", "reply", "email", "memo", "contract", "other"]
Status = Literal["draft", "in_review", "changes_requested", "approved"]
ApprovalMode = Literal["any", "all"]


class Person(BaseModel):
    id: uuid.UUID
    name: str


class DraftCreate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    kind: Kind = "other"
    content: str = Field(default="", max_length=200_000)
    from_message_id: uuid.UUID | None = Field(default=None, description="Start from an Assistant answer")
    template: str | None = Field(
        default=None, max_length=60, description="Start from a contract template (GET /v1/drafts/templates)"
    )
    contract_type: str | None = Field(default=None, min_length=1, max_length=60, examples=["NDA"])
    contract_value: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)


class DraftUpdate(BaseModel):
    """Only the fields you send change; send null to clear the contract type or value."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    kind: Kind | None = None
    contract_type: str | None = Field(default=None, max_length=60)
    contract_value: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)


class TemplateOut(BaseModel):
    key: str
    name: str
    contract_type: str
    description: str


class FromStudio(BaseModel):
    studio_document_id: uuid.UUID
    title: str | None = Field(default=None, max_length=200)
    kind: Kind | None = Field(default=None, description="Default: contract for studio contracts, else other")
    contract_type: str | None = Field(default=None, min_length=1, max_length=60)
    contract_value: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)


class VersionCreate(BaseModel):
    content: str = Field(max_length=200_000)
    base_version_no: int = Field(ge=1, description="The version you started editing from")
    note: str | None = Field(default=None, max_length=300)
    force: bool = Field(default=False, description="Save on top even if someone saved a newer version")


class VersionOut(BaseModel):
    version_no: int
    note: str | None
    created_by: Person
    created_at: datetime
    chars: int
    contributors: list[Person] = Field(default_factory=list, description="Everyone whose changes are in it")


class VersionContent(VersionOut):
    content: str


ApproverStatus = Literal["pending", "approved", "changes_requested", "not_needed", "withdrawn"]


class ApproverOut(BaseModel):
    user: Person
    status: ApproverStatus
    note: str | None
    decided_at: datetime | None
    groups: list[str] = Field(description="Keys of the groups this person counts for")


class ApprovalGroup(BaseModel):
    """Who must approve: the people the author chose, or a firm rule. Every group must be satisfied."""

    key: str = Field(description='"chosen", or the id of a firm approval rule')
    label: str
    mode: ApprovalMode = Field(description="any: one approval is enough; all: everyone in it must approve")
    satisfied: bool = False


class ReviewOut(BaseModel):
    id: uuid.UUID
    version_no: int
    status: Literal["pending", "approved", "changes_requested", "withdrawn"]
    requested_by: Person
    reviewer: Person = Field(description="The first approver (kept for older clients)")
    message: str | None
    decision_note: str | None
    decided_at: datetime | None
    created_at: datetime
    mode: ApprovalMode = "any"
    approvers: list[ApproverOut] = Field(default_factory=list)
    groups: list[ApprovalGroup] = Field(default_factory=list)
    decided_by: Person | None = None


class CommentOut(BaseModel):
    id: uuid.UUID
    version_no: int
    author: Person | None = Field(description="Null for a comment from outside the firm (see guest_name)")
    body: str
    quote: str | None
    resolved_by: Person | None
    resolved_at: datetime | None
    created_at: datetime
    parent_id: uuid.UUID | None = Field(default=None, description="Set on a reply: the comment it answers")
    external: bool = Field(
        default=False, description="Made through a guest link, by someone outside the firm"
    )
    guest_name: str | None = None
    guest_link_label: str | None = None
    mentions: list[Person] = Field(default_factory=list)


class GuestLinkOut(BaseModel):
    id: uuid.UUID
    label: str
    version_no: int = Field(description="The version the guest sees")
    can_comment: bool
    expires_at: datetime
    revoked_at: datetime | None
    revoked_by: Person | None
    created_by: Person
    created_at: datetime
    views: int
    last_seen_at: datetime | None
    active: bool


class GuestLinkCreate(BaseModel):
    label: str = Field(min_length=1, max_length=200, examples=["Zenith Ltd (their counsel)"])
    expires_on: date = Field(description="Last day the link works; at most 30 days from today")
    can_comment: bool = False


class GuestLinkCreated(BaseModel):
    link: GuestLinkOut
    token: str = Field(description="Shown once. The guest page is /ui/#/guest/<token>")
    path: str = Field(description="Console path of the guest page, to put after the app's address")


class PresenceOut(BaseModel):
    user: Person
    editing: bool
    seen_at: datetime


class ActivityOut(BaseModel):
    action: str
    actor: Person | None
    detail: dict[str, Any]
    at: datetime


class DraftSummary(BaseModel):
    id: uuid.UUID
    matter_id: uuid.UUID
    title: str
    kind: Kind
    status: Status
    current_version_no: int
    approved_version_no: int | None
    updated_by: Person
    updated_at: datetime
    reviewer: Person | None = None  # first pending approver, if any
    approvers: list[Person] = Field(default_factory=list, description="Approvers who have not decided yet")
    contract_type: str | None = None
    contract_value: float | None = None


class DraftDetail(DraftSummary):
    content: str
    sources: list[dict[str, Any]]
    approved_by: Person | None
    approved_at: datetime | None
    created_by: Person
    created_at: datetime
    my_matter_role: str
    can_edit: bool
    versions: list[VersionOut]
    reviews: list[ReviewOut]
    comments: list[CommentOut]
    present: list[PresenceOut]
    activity: list[ActivityOut]
    live: "LiveInfo"
    suggestions: list["SuggestionOut"]
    signatures: list["SignatureOut"] = Field(
        default_factory=list, description="E-signature envelopes, newest first"
    )
    template: str | None = None
    origin: dict[str, Any] = Field(
        default_factory=dict, description="Studio document or Word file it came from"
    )
    guest_links: list[GuestLinkOut] = Field(default_factory=list)


SignatureStatus = Literal["sent", "delivered", "completed", "declined", "voided", "failed"]
SignerStatus = Literal["created", "sent", "delivered", "signed", "declined", "voided"]


class SignerOut(BaseModel):
    name: str
    email: str
    routing_order: int
    status: SignerStatus
    signed_at: datetime | None
    declined_reason: str | None
    user: Person | None = Field(default=None, description="Set when the signer is a member of the firm")


class SignatureOut(BaseModel):
    id: uuid.UUID
    draft_id: uuid.UUID
    version_no: int = Field(description="The approved version that was sent; later edits never change it")
    provider: Literal["docusign", "fake"]
    envelope_id: str
    status: SignatureStatus
    subject: str
    message: str | None
    sent_by: Person
    sent_at: datetime
    completed_at: datetime | None
    voided_reason: str | None
    last_checked_at: datetime | None
    last_error: str | None
    signed_document_id: uuid.UUID | None = Field(description="Signed PDF, stored in the matter's Vault")
    certificate_document_id: uuid.UUID | None = Field(description="Provider's certificate of completion")
    signers: list[SignerOut]


class LiveInfo(BaseModel):
    """The shared working copy everyone types into (Step 2c)."""

    available: bool = Field(description="False where the server cannot run live editing; use versions only")
    unsaved_changes: bool = Field(description="The working copy differs from the current version")
    contributors: list[Person] = Field(description="Who changed the working copy since the current version")


class LiveSave(BaseModel):
    note: str | None = Field(default=None, max_length=300)


class LiveText(BaseModel):
    text: str
    unsaved_changes: bool
    current_version_no: int


class Selection(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    start: int = Field(ge=0, description="Where the selection starts in the working copy (a hint)")


class SuggestionCreate(BaseModel):
    instruction: str = Field(
        min_length=3, max_length=1000, examples=["Tighten the indemnity and cite the SPA"]
    )
    selection: Selection | None = Field(default=None, description="Omit to work on the whole draft")
    use_documents: bool = Field(default=True, description="Ground the edit in this matter's documents")
    model: str = Field(default="auto", max_length=100)


SuggestionStatus = Literal["pending", "accepted", "rejected", "stale"]


class SuggestionOut(BaseModel):
    id: uuid.UUID
    requested_by: Person
    instruction: str
    scope: Literal["selection", "draft"]
    quote: str
    replacement: str
    explanation: str
    diff: list["DiffOp"]
    sources: list[dict[str, Any]]
    warnings: list[str]
    status: SuggestionStatus
    decided_by: Person | None
    decided_at: datetime | None
    model: str | None
    cost_usd: float
    created_at: datetime


class Head(BaseModel):
    """Small, frequent poll: is there a newer version, who else is here."""

    current_version_no: int
    status: Status
    updated_by: Person
    updated_at: datetime
    present: list[PresenceOut]


class PresenceIn(BaseModel):
    editing: bool = False


class ReviewRequest(BaseModel):
    """Choose one or more approvers. For a contract, the firm's approval rules add theirs (see /review/required)."""

    reviewer_id: uuid.UUID | None = Field(default=None, description="One approver (older clients)")
    reviewer_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    mode: ApprovalMode = Field(default="any", description="For the approvers chosen here: any one, or all")
    message: str | None = Field(default=None, max_length=2000)


class RequiredApprovers(BaseModel):
    """What the firm's approval rules require for this draft, before it is sent."""

    groups: list[ApprovalGroup]
    people: dict[str, list[Person]] = Field(description="Group key → the people in it")
    problems: list[str] = Field(description="Rules that cannot be met on this matter, and why")


class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=120, examples=["Contracts over ₹1 crore"])
    contract_type: str | None = Field(default=None, min_length=1, max_length=60, description="Null: any type")
    min_value: Decimal | None = Field(
        default=None, ge=0, max_digits=18, decimal_places=2, description="Null: any value"
    )
    approver_roles: list[Literal["lead", "partner"]] = Field(default_factory=list, max_length=2)
    approver_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    mode: ApprovalMode = "any"
    active: bool = True


class RuleOut(RuleIn):
    id: uuid.UUID
    approvers: list[Person]
    updated_by: Person
    updated_at: datetime


class ReviewDecision(BaseModel):
    decision: Literal["approve", "request_changes"]
    note: str | None = Field(default=None, max_length=2000)


class CommentCreate(BaseModel):
    body: str = Field(
        min_length=1, max_length=4000, description="Write @Name to notify someone on the matter"
    )
    quote: str | None = Field(default=None, max_length=2000)
    parent_id: uuid.UUID | None = Field(default=None, description="Reply to this comment")


class GuestComment(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    author_name: str
    from_firm: bool = Field(description="Written by the firm, not by a guest")
    body: str
    quote: str | None
    created_at: datetime


class GuestView(BaseModel):
    """What someone outside the firm sees through a guest link."""

    title: str
    firm_name: str
    label: str
    version_no: int
    content: str
    can_comment: bool
    expires_at: datetime
    comments: list[GuestComment]


class GuestCommentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100, description="Your name, shown to the firm")
    body: str = Field(min_length=1, max_length=4000)
    quote: str | None = Field(default=None, max_length=2000)
    parent_id: uuid.UUID | None = None


class DiffOp(BaseModel):
    op: Literal["equal", "insert", "delete"]
    text: str


class DiffOut(BaseModel):
    from_version: int
    to_version: int
    ops: list[DiffOp]
    inserted_words: int
    deleted_words: int


DraftDetail.model_rebuild()
SuggestionOut.model_rebuild()
