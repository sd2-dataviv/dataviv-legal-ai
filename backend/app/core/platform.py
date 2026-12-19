"""WorkflowHub, the hosting platform: people signing in, and other apps and AI agents using the shared API.

Sign-in (DATAVIV_PLATFORM_SSO): the person's platform token is the session. The console sends it as
Authorization: Bearer on every call and the platform's auth service says whose it is; see app/api/auth.py.

node.yaml lists the shared endpoints under `api:`. The platform forwards each call as the person asking,
never as the app's owner, and adds X-Wfh-User: an HS256 JWT signed with this app's WFH_APP_API_SECRET
(issuer "workflowhub", audience WFH_APP_API_AUDIENCE) naming that person. A script may instead send the
person's platform token as X-Auth-Token, which the platform's auth service vouches for.

Either way the caller becomes their own Dataviv user (known by the platform's user id; an account with the same
e-mail is linked on first sight), inside that user's firm and with that user's role, so row-level security,
matter membership and ethical walls apply exactly as in the console.
Tokens and signed headers are never logged.
"""

import hashlib
import logging
import threading
import time
import uuid
from typing import cast

import httpx
import jwt
from sqlalchemy import text

from app.core import audit
from app.core.config import get_settings, parse_platform_roles
from app.core.errors import Forbidden, Unauthorised, Unavailable
from app.core.security import Principal, Role, principal_from_token
from app.db.session import get_engine, tenant_session

log = logging.getLogger("dataviv.platform")

# Tests swap in an httpx.MockTransport; None = the real network.
transport: httpx.AsyncBaseTransport | None = None

_cache: dict[str, tuple[float, dict[str, str]]] = {}
_lock = threading.Lock()
CACHE_SECONDS = 60


def identity_from_wfh_user(header: str) -> dict[str, str]:
    """Check the platform's signed X-Wfh-User header; returns {"sub", "email", "name"}."""
    s = get_settings()
    if s.wfh_app_api_secret is None:
        raise Unauthorised("The shared API is not enabled here (WFH_APP_API_SECRET is not set)")
    try:
        claims = jwt.decode(
            header,
            s.wfh_app_api_secret.get_secret_value(),
            algorithms=["HS256"],
            audience=s.wfh_app_api_audience,
            issuer="workflowhub",
            options={"verify_aud": bool(s.wfh_app_api_audience), "require": ["sub", "iss"]},
        )
    except jwt.PyJWTError as exc:
        log.warning("[platform] X-Wfh-User rejected: %s", type(exc).__name__)
        raise Unauthorised("Invalid X-Wfh-User") from exc
    return {
        "sub": str(claims["sub"]),
        "email": str(claims.get("email") or ""),
        "name": str(claims.get("name") or ""),
    }


async def identity_from_platform_token(token: str) -> dict[str, str]:
    """Ask the platform's auth service who owns `token` (cached for a minute)."""
    s = get_settings()
    if not s.wfh_auth_service_url:
        raise Unavailable("Platform sign-in is not available here (WFH_AUTH_SERVICE_URL is not set)")
    key = hashlib.sha256(token.encode()).hexdigest()
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
    url = s.wfh_auth_service_url.rstrip("/") + "/tokens/details"
    try:
        async with httpx.AsyncClient(transport=transport, timeout=8) as client:
            r = await client.get(url, headers={"X-Auth-Token": token})
    except httpx.HTTPError as exc:
        log.warning("[platform] auth service unreachable: %s", type(exc).__name__)
        raise Unavailable("The platform's auth service is not reachable") from exc
    if r.status_code >= 500:
        log.warning("[platform] auth service failed (%s)", r.status_code)
        raise Unavailable("The platform's auth service is not working right now")
    if r.status_code != 200:
        log.warning("[platform] platform token rejected by the auth service (%s)", r.status_code)
        raise Unauthorised("Invalid or expired platform session")
    try:
        data = r.json()
    except ValueError:
        data = None
    if not isinstance(data, dict) or not data.get("sub"):
        raise Unauthorised("Invalid or expired platform session")
    info = {
        "sub": str(data["sub"]),
        "email": str(data.get("email") or ""),
        "name": str(data.get("full_name") or ""),
    }
    with _lock:
        if len(_cache) > 1000:
            _cache.clear()
        _cache[key] = (now + CACHE_SECONDS, info)
    return info


async def _users_by_email(email: str) -> list[tuple[uuid.UUID, uuid.UUID, str, str]]:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text("SELECT user_id, firm_id, role, email FROM platform_user_by_email(:e)"), {"e": email}
        )
        return [(r[0], r[1], r[2], r[3]) for r in rows]


REFUSALS = {
    "inactive": "Your Dataviv account is switched off: ask a firm admin",
    "ambiguous": "This e-mail has Dataviv accounts in more than one firm, so the caller is ambiguous",
    "email_taken": "The Dataviv account with this e-mail belongs to another platform user or is switched off",
    "no_email": "Your platform account has no e-mail address, so a Dataviv account cannot be set up",
}


async def principal_for_platform_user(info: dict[str, str]) -> Principal:
    """The Dataviv user a platform user acts as: known by platform id, linked by e-mail or created at first."""
    s = get_settings()
    email = info.get("email", "").strip()
    async with get_engine().begin() as conn:
        row = (
            await conn.execute(
                text("SELECT * FROM platform_sign_in(:sub, :email, :name, :firm, :firm_name, :new, :fixed)"),
                {
                    "sub": info["sub"],
                    "email": email,
                    "name": info.get("name", ""),
                    "firm": s.platform_firm_id,
                    "firm_name": s.platform_firm_name,
                    "new": s.platform_new_user_role,
                    "fixed": parse_platform_roles(s.platform_roles).get(email.lower()),
                },
            )
        ).one()
    if row.outcome in REFUSALS:
        log.warning("[platform] platform user %s refused: %s", info["sub"], row.outcome)
        raise Forbidden(REFUSALS[row.outcome])
    if row.outcome == "unknown":
        return await _demo_user(info["sub"], email)
    p = Principal(user_id=row.user_id, firm_id=row.firm_id, role=cast(Role, row.role), email=row.email)
    if row.outcome != "ok":  # first sign-in
        log.info("[platform] platform user %s: account %s (%s)", info["sub"], row.outcome, p.role)
        async with tenant_session(p.firm_id) as db:
            await audit.record(
                db, p, f"user.platform_{row.outcome}", "user", p.user_id, detail={"platform_id": info["sub"]}
            )
    return p


async def _demo_user(sub: str, email: str) -> Principal:
    """Dev/test without platform sign-in: an unknown caller may act as the configured demo user."""
    s = get_settings()
    rows = []
    if s.dev_auth_enabled and s.platform_fallback_email:
        rows = (await _users_by_email(s.platform_fallback_email))[:1]
    if not rows:
        raise Forbidden(
            f"No Dataviv account for {email or 'this platform user'}: ask a firm admin to add one"
        )
    user_id, firm_id, role, user_email = rows[0]
    log.info("[platform] caller %s has no Dataviv account: acting as demo user %s", sub, user_email)
    return Principal(user_id=user_id, firm_id=firm_id, role=cast(Role, role), email=user_email)


async def principal_from_bearer(token: str) -> Principal:
    """Who a bearer token belongs to: the platform's token with platform sign-in on, otherwise our own."""
    if get_settings().platform_sso:
        return await principal_for_platform_user(await identity_from_platform_token(token))
    return await current_account(principal_from_token(token))


async def current_account(p: Principal) -> Principal:
    """Our own tokens (dev identities, OIDC) carry a role from when they were issued. The account as it is now
    decides: a firm admin may have changed the role or switched the account off since (platform sign-in reads
    the account on every request already, in platform_sign_in)."""
    async with tenant_session(p.firm_id) as db:
        row = (
            await db.execute(text("SELECT role, is_active FROM users WHERE id = :u"), {"u": p.user_id})
        ).first()
    if row is None:
        raise Unauthorised("Invalid or expired token")
    if not row.is_active:
        raise Forbidden(REFUSALS["inactive"])
    if row.role == p.role:
        return p
    return Principal(user_id=p.user_id, firm_id=p.firm_id, role=cast(Role, row.role), email=p.email)


async def platform_password_login(email: str, password: str) -> str:
    """Swap a platform e-mail and password for a platform token (the fallback form). Neither is logged."""
    s = get_settings()
    if not s.wfh_auth_service_url:
        raise Unavailable("Platform sign-in is not available here (WFH_AUTH_SERVICE_URL is not set)")
    url = s.wfh_auth_service_url.rstrip("/") + "/users/login"
    try:
        async with httpx.AsyncClient(transport=transport, timeout=10) as client:
            r = await client.post(url, json={"email": email, "password": password})
    except httpx.HTTPError as exc:
        log.warning("[platform] auth service unreachable: %s", type(exc).__name__)
        raise Unavailable("The platform's auth service is not reachable") from exc
    if r.status_code >= 500:
        raise Unavailable("The platform's auth service is not working right now")
    try:
        data = r.json()
    except ValueError:
        data = None
    token = data.get("access_token") if isinstance(data, dict) else None
    if r.status_code != 200 or not token:
        detail = data.get("detail") if isinstance(data, dict) else None
        raise Unauthorised(detail if isinstance(detail, str) else "Wrong e-mail or password")
    return str(token)
