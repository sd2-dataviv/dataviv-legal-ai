"""Platform sign-in endpoints. The hosting platform's gate and the console call these exact paths.

There is no session of our own: what comes back as `access_token` is the platform token that was sent in, and
every request carries it (app/core/platform.py checks it with the platform's auth service).
"""

import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field, SecretStr

from app.api.deps import CurrentPrincipal
from app.core.config import get_settings
from app.core.errors import NotFound
from app.core.models import Firm, User
from app.core.platform import (
    identity_from_platform_token,
    platform_password_login,
    principal_for_platform_user,
)
from app.core.security import Principal
from app.db.session import tenant_session

router = APIRouter(prefix="/api/auth", tags=["auth"])


class PlatformConfig(BaseModel):
    sso_enabled: bool


class SignedInUser(BaseModel):
    user_id: uuid.UUID
    firm_id: uuid.UUID
    firm_name: str
    name: str
    email: str
    role: str


class Session(BaseModel):
    access_token: str
    user: SignedInUser


class PlatformToken(BaseModel):
    token: str = Field(min_length=1, max_length=8192)


class PasswordLogin(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: SecretStr = Field(min_length=1, max_length=1024)


async def _user(p: Principal) -> SignedInUser:
    async with tenant_session(p.firm_id) as db:
        user, firm = await db.get(User, p.user_id), await db.get(Firm, p.firm_id)
        if user is None or firm is None:
            raise NotFound("User not found")
        return SignedInUser(
            user_id=user.id,
            firm_id=firm.id,
            firm_name=firm.name,
            name=user.name,
            email=user.email,
            role=user.role,
        )


async def _session(token: str) -> Session:
    p = await principal_for_platform_user(await identity_from_platform_token(token))
    return Session(access_token=token, user=await _user(p))


def _require_sso() -> None:
    if not get_settings().platform_sso:
        raise NotFound("Platform sign-in is off here")


@router.get("/platform-config")
async def platform_config() -> PlatformConfig:
    """Public. `sso_enabled: true` tells the platform's gate to sign people in automatically."""
    return PlatformConfig(sso_enabled=get_settings().platform_sso)


@router.post("/platform-session")
async def platform_session(body: PlatformToken) -> Session:
    """Automatic sign-in: check the platform token the browser hands over."""
    _require_sso()
    return await _session(body.token)


@router.post("/login")
async def login(body: PasswordLogin) -> Session:
    """The fallback form: the person's platform e-mail and password."""
    _require_sso()
    return await _session(await platform_password_login(body.email.strip(), body.password.get_secret_value()))


@router.get("/me")
async def me(p: CurrentPrincipal) -> SignedInUser:
    return await _user(p)
