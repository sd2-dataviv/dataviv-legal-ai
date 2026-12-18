import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.modules.contracts.dates import State


class PersonStats(BaseModel):
    """One person's contract work. Closures count for whoever marked the deadline done."""

    user_id: uuid.UUID
    name: str
    firm_role: str
    open_assigned: int = Field(description="Open deadlines assigned to them")
    overdue_assigned: int = Field(description="Of those, past their date")
    closed: int = Field(description="Deadlines they marked done in the period")
    closed_on_time: int = Field(description="Of those, done on or before the due date")
    checked: int = Field(description="Contracts and dates they confirmed against the document in the period")
    decided: int = Field(description="Draft approvals and workflow approvals they decided in the period")
    decision_hours: float | None = Field(description="Average hours from request to their decision")
    waiting_on_them: int = Field(description="Draft approvals sent to them and not decided yet")


class Week(BaseModel):
    start: date = Field(description="Monday")
    added: int = Field(description="Deadlines added that week")
    closed: int
    on_time: int


class Month(BaseModel):
    month: date = Field(description="First day of the month")
    contracts_ending: int
    notice_days: int = Field(description="Open last-days-to-give-notice falling in the month")


class Insights(BaseModel):
    """Counts only: no matter, contract or document titles, so the firm view reveals no confidential work."""

    scope: Literal["matter", "matters", "firm"]
    days: int
    today: date
    generated_at: datetime
    matters: int
    contracts: int
    by_state: dict[State, int]
    endings: list[Month] = Field(description="The next 12 months")
    open_deadlines: int
    overdue: int
    next_7: int
    next_30: int
    to_check: int
    overdue_unassigned: int
    closed: int = Field(description="Deadlines done in the period")
    closed_on_time: int
    on_time_rate: float | None = Field(description="closed_on_time / closed, or null when nothing closed")
    dismissed: int
    approvals_decided: int
    decision_hours: float | None
    weeks: list[Week]
    people: list[PersonStats]
    people_limited: bool = Field(description="True when you only see your own row (associates and below)")
