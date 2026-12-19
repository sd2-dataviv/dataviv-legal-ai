import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

FirmRole = Literal["partner", "associate", "junior", "paralegal", "admin", "client"]


class AdminUser(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    role: str
    is_active: bool
    platform_linked: bool  # has signed in through the platform at least once
    role_fixed: bool  # the deployment sets this person's role (DATAVIV_PLATFORM_ROLES); change it there
    matters: int
    leads: int  # matters where they are lead or partner
    created_at: datetime
    last_active_at: datetime | None


class AdminUserUpdate(BaseModel):
    role: FirmRole | None = None
    is_active: bool | None = None


class AIPlace(BaseModel):
    backend: str
    model: str | None
    where: str
    leaves_office: bool  # document text is sent outside the office network
    note: str | None


class FixedRole(BaseModel):
    email: str
    role: str


class Deployment(BaseModel):
    env: str
    sign_in: Literal["platform", "development", "oidc"]
    new_user_role: str | None  # platform sign-in: role for someone seen for the first time; None = refused
    fixed_roles: list[FixedRole]
    ai: AIPlace
    search: AIPlace
    esign: Literal["off", "test", "docusign"]
    simulated_signing: bool
    reminder_emails: bool
    mail_server_set: bool


class AdminWall(BaseModel):
    user_id: uuid.UUID
    name: str
    reason: str
    created_at: datetime
    created_by: str


class AdminMatter(BaseModel):
    id: uuid.UUID
    title: str
    client_name: str
    status: str
    created_at: datetime
    closed_at: datetime | None
    leads: list[str]
    members: int
    walls: list[AdminWall]


class AuditRow(BaseModel):
    id: int
    created_at: datetime
    actor_id: uuid.UUID | None
    actor_name: str | None
    action: str
    object_type: str
    object_id: str | None
    matter_id: uuid.UUID | None
    matter_title: str | None
    detail: dict[str, Any]


class AuditPage(BaseModel):
    events: list[AuditRow]
    next_before_id: int | None  # pass as before_id for the next (older) page; None = no more


class AuditFacets(BaseModel):
    actions: list[str]
    object_types: list[str]


class AuditCheck(BaseModel):
    intact: bool
    checked: int
    first_bad_id: int | None


class AuditFilters(BaseModel):
    actor_id: uuid.UUID | None = None
    action: str | None = Field(default=None, max_length=100)  # "matter." matches every matter action
    object_type: str | None = Field(default=None, max_length=100)
    object_id: str | None = Field(default=None, max_length=200)
    matter_id: uuid.UUID | None = None
    since: date | None = None  # India time, inclusive
    until: date | None = None  # India time, inclusive
