import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.modules.contracts.dates import State
from app.modules.contracts.schemas import Stage


class PersonStats(BaseModel):
    """One person's contract work. A contract closed counts for whoever signed, renewed or ended it; a deadline
    done for whoever marked it done."""

    user_id: uuid.UUID
    name: str
    firm_role: str
    open_assigned: int = Field(description="Open deadlines assigned to them")
    overdue_assigned: int = Field(description="Of those, past their date")
    contracts_closed: int = Field(
        default=0, description="Contracts they had signed, renewed or ended in the period"
    )
    closed: int = Field(description="Contract deadlines they marked done in the period")
    closed_on_time: int = Field(description="Of those, done on or before the due date")
    checked: int = Field(
        description="Contracts, and dates found in documents, they confirmed against the document in the period"
    )
    decided: int = Field(description="Contract draft approvals and contract workflow approvals they decided")
    decision_hours: float | None = Field(description="Average hours from request to their decision")
    waiting_on_them: int = Field(description="Draft approvals sent to them and not decided yet")


class Week(BaseModel):
    start: date = Field(description="Monday")
    added: int = Field(description="Contract deadlines added that week")
    closed: int
    on_time: int
    contracts_closed: int = Field(default=0, description="Contracts signed, renewed or ended that week")


class Month(BaseModel):
    month: date = Field(description="First day of the month")
    contracts_ending: int
    notice_days: int = Field(description="Open last-days-to-give-notice falling in the month")


class Bucket(BaseModel):
    """Contracts grouped by type, owner or client. Pending (unsigned) and ended contracts are not counted."""

    key: str = Field(description="The type, the owner's id or the client's name; '' = not stated")
    label: str
    contracts: int
    ending_soon: int = Field(description="Of those, ending within the 'expiring' window")
    amounts: dict[str, float] = Field(description="Total value by currency, where an amount is recorded")


class Insights(BaseModel):
    """Counts only: no matter, contract or document titles, so the firm view reveals no confidential work."""

    scope: Literal["matter", "matters", "firm"]
    days: int
    today: date
    generated_at: datetime
    matters: int
    contracts: int
    by_state: dict[State, int]
    by_stage: dict[Stage, int] = Field(description="Where contracts are between first draft and signature")
    by_type: list[Bucket]
    by_owner: list[Bucket]
    by_client: list[Bucket]
    amounts: dict[str, float] = Field(description="Value of live signed contracts by currency")
    shared_contracts: int = Field(
        default=0, description="Contracts shared with you, included in these figures"
    )
    endings: list[Month] = Field(description="The next 12 months")
    open_deadlines: int
    overdue: int
    next_7: int
    next_30: int
    to_check: int
    overdue_unassigned: int
    contracts_signed: int = Field(description="Contracts signed in the period")
    contracts_renewed: int = Field(description="Contracts renewed in the period")
    contracts_ended: int = Field(
        description="Contracts terminated, or that reached their end without renewal"
    )
    contracts_closed: int = Field(description="Signed + renewed + ended")
    closed: int = Field(description="Contract deadlines done in the period")
    closed_on_time: int
    late: int = Field(description="Contract deadlines past their date and still open")
    on_time_rate: float | None = Field(
        description="Done on time / (done + still overdue); null when there is nothing to measure"
    )
    dismissed: int
    approvals_decided: int
    decision_hours: float | None
    weeks: list[Week]
    people: list[PersonStats]
    people_limited: bool = Field(description="True when you only see your own row (associates and below)")
