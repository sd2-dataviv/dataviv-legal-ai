import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class NotificationOut(BaseModel):
    id: uuid.UUID
    kind: str
    title: str
    body: str | None
    link: str | None = Field(description="A console path, e.g. /matters/<id>/drafts/<id>")
    read_at: datetime | None
    created_at: datetime


class NotificationList(BaseModel):
    unread: int
    items: list[NotificationOut] = Field(description="Unread first, then newest first")


class UnreadCount(BaseModel):
    unread: int


class Requester(BaseModel):
    id: uuid.UUID
    name: str


class WaitingApproval(BaseModel):
    """Something waiting for my decision, wherever it is: a draft, a workflow step or an agent action."""

    subject: Literal["draft", "workflow", "agent"]
    id: uuid.UUID = Field(description="The draft id, or the approval id for workflows and agents")
    matter_id: uuid.UUID
    matter_title: str
    title: str
    message: str | None
    requested_by: Requester
    requested_at: datetime
    version_no: int | None = None
    link: str = Field(description="Console path that opens it")
