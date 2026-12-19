"""Platform sign-in (SSO): the platform token is the session, checked with the platform's auth service.

The auth service is a mock here: each test person has a token "tok-<name>" that it vouches for.
"""

import asyncio
import uuid
from collections.abc import Iterable, Iterator
from typing import cast

import httpx
import pytest
from fastapi.routing import APIRoute, APIWebSocketRoute
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.websockets import WebSocket

from app.api.deps import get_principal
from app.core import platform
from app.core.config import Settings, get_settings
from app.core.security import issue_dev_token
from app.main import create_app
from app.modules.drafts import live
from tests.conftest import World

FIRM = uuid.UUID("00000000-0000-4000-8000-0000000000aa")


class AuthService:
    """The platform's auth service: who each token belongs to."""

    def __init__(self) -> None:
        self.people: dict[str, dict[str, str]] = {}
        self.down = False
        self.status: int | None = None

    def person(self, name: str, email: str | None = None, sub: str | None = None) -> dict[str, str]:
        token = f"tok-{name}-{uuid.uuid4().hex[:6]}"
        self.people[token] = {
            "sub": sub or uuid.uuid4().hex,
            "email": f"{name}-{uuid.uuid4().hex[:6]}@firm.example" if email is None else email,
            "full_name": name.title(),
        }
        return {"Authorization": f"Bearer {token}"}

    def info(self, headers: dict[str, str]) -> dict[str, str]:
        return self.people[headers["Authorization"].removeprefix("Bearer ")]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("no route", request=request)
        if self.status:
            return httpx.Response(self.status)
        if request.url.path == "/api/users/login":
            body = httpx.Response(200, content=request.content).json()
            for token, who in self.people.items():
                if who["email"] == body["email"] and body["password"] == "right-password":
                    return httpx.Response(200, json={"access_token": token})
            return httpx.Response(401, json={"detail": "Incorrect email or password"})
        who = self.people.get(request.headers.get("X-Auth-Token", ""))
        return httpx.Response(200, json=who) if who else httpx.Response(401, json={"detail": "expired"})


@pytest.fixture
def sso(monkeypatch: pytest.MonkeyPatch) -> Iterator[AuthService]:
    s = get_settings()
    monkeypatch.setattr(s, "platform_sso", True)
    monkeypatch.setattr(s, "platform_new_user_role", "associate")
    monkeypatch.setattr(s, "platform_roles", "")
    monkeypatch.setattr(s, "platform_fallback_email", "partner@sharma.in")  # must never apply with SSO
    monkeypatch.setattr(s, "wfh_auth_service_url", "http://auth.platform.test/api")
    service = AuthService()
    platform.transport = httpx.MockTransport(service)
    platform._cache.clear()
    yield service
    platform.transport = None
    platform._cache.clear()


async def test_the_gate_sees_sign_in_on_only_when_it_is_on(
    client: AsyncClient, sso: AuthService, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = await client.get("/api/auth/platform-config")
    assert (r.status_code, r.json()) == (200, {"sso_enabled": True})
    monkeypatch.setattr(get_settings(), "platform_sso", False)
    assert (await client.get("/api/auth/platform-config")).json() == {"sso_enabled": False}
    assert (await client.post("/api/auth/platform-session", json={"token": "x"})).status_code == 404


async def test_first_sign_in_creates_one_account_and_later_ones_reuse_it(
    client: AsyncClient, sso: AuthService, owner_engine: AsyncEngine
) -> None:
    h = sso.person("meera")
    token = h["Authorization"].removeprefix("Bearer ")
    r = await client.post("/api/auth/platform-session", json={"token": token})
    assert r.status_code == 200, r.text
    assert r.json()["access_token"] == token  # no session of our own
    user = r.json()["user"]
    assert (user["name"], user["role"], user["firm_id"]) == ("Meera", "associate", str(FIRM))
    assert (await client.get("/api/auth/me", headers=h)).json() == user
    assert (await client.get("/v1/me", headers=h)).json()["user_id"] == user["user_id"]

    # The platform's id decides, not the e-mail: a changed address is still the same person
    sso.info(h)["email"] = "meera.new@firm.example"
    platform._cache.clear()
    assert (await client.get("/v1/me", headers=h)).json()["user_id"] == user["user_id"]
    async with owner_engine.connect() as conn:
        seen = await conn.scalar(
            text(
                "SELECT count(*) FROM audit_events WHERE actor_id = :u AND action = 'user.platform_created'"
            ),
            {"u": user["user_id"]},
        )
    assert seen == 1


async def test_several_first_requests_at_once_create_one_account(
    client: AsyncClient, sso: AuthService
) -> None:
    h = sso.person("rush")
    rs = await asyncio.gather(*(client.get("/v1/me", headers=h) for _ in range(6)))
    assert {r.status_code for r in rs} == {200}
    assert len({r.json()["user_id"] for r in rs}) == 1


async def test_people_see_only_their_own_matters(client: AsyncClient, sso: AuthService, world: World) -> None:
    a, b = sso.person("a"), sso.person("b")
    body = {"title": "Private matter", "client_name": "Client", "matter_type": "litigation"}
    r = await client.post("/v1/matters", json=body, headers=a)
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    assert mid in {m["id"] for m in (await client.get("/v1/matters", headers=a)).json()}
    assert mid not in {m["id"] for m in (await client.get("/v1/matters", headers=b)).json()}
    assert (await client.get(f"/v1/matters/{mid}", headers=b)).status_code == 404
    emails = {u["email"] for u in (await client.get("/v1/users", headers=a)).json()}
    assert not emails & {"partner@sharma.in", "partner@mehta.in"}  # other firms stay invisible


async def test_bad_tokens_are_401_and_an_auth_service_that_is_down_is_503(
    client: AsyncClient, sso: AuthService, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = sso.person("good")
    bad = {"Authorization": "Bearer nobody"}
    assert (await client.get("/v1/matters", headers=bad)).status_code == 401
    assert (await client.post("/api/auth/platform-session", json={"token": "nobody"})).status_code == 401
    assert (await client.get("/v1/matters")).status_code == 401
    sso.down = True
    assert (await client.get("/v1/matters", headers=good)).status_code == 503
    sso.down, sso.status = False, 502
    assert (await client.get("/v1/matters", headers=good)).status_code == 503
    sso.status = None
    monkeypatch.setattr(get_settings(), "wfh_auth_service_url", None)
    assert (await client.get("/v1/matters", headers=good)).status_code == 503


async def test_nobody_gets_in_around_the_platform(
    client: AsyncClient, sso: AuthService, world: World
) -> None:
    """The demo conveniences would hand out anyone's session: all of them are off, in dev too."""
    get_settings().platform_sso = False
    own = issue_dev_token(world.partner_a.id, world.firm_a, "partner", world.partner_a.email)
    get_settings().platform_sso = True
    assert get_settings().env == "test"
    assert (await client.get("/v1/dev/identities")).status_code == 404
    body = {
        "user_id": str(world.partner_a.id),
        "firm_id": str(world.firm_a),
        "role": "partner",
        "email": world.partner_a.email,
    }
    assert (await client.post("/v1/dev/token", json=body)).status_code == 401
    # a token signed with our own (well-known) dev secret is just an unknown platform token
    assert (await client.get("/v1/matters", headers={"Authorization": f"Bearer {own}"})).status_code == 401


async def test_every_private_route_needs_a_signed_in_person() -> None:
    public = {
        "/health",
        "/",
        "/api/auth/platform-config",
        "/api/auth/platform-session",  # both check the platform token or password themselves
        "/api/auth/login",
        "/v1/dev/identities",  # off outside local dev
        "/v1/dev/token",
        "/v1/esign/docusign/connect",  # signed by DocuSign
        "/v1/guest",  # guest links (C4): the link's own token, checked against its hash
        "/v1/guest/comments",
    }

    def needs_principal(route: APIRoute) -> bool:
        todo = [route.dependant]
        while todo:
            d = todo.pop()
            if d.call is get_principal:
                return True
            todo += d.dependencies
        return False

    def walk(routes: Iterable[object]) -> Iterator[object]:
        for r in routes:
            inner = getattr(r, "original_router", None)  # newer FastAPI keeps included routers whole
            if inner is None:
                yield r
            else:
                yield from walk(inner.routes)

    routes = list(walk(create_app().routes))
    private = [r for r in routes if isinstance(r, APIRoute) and needs_principal(r)]
    open_routes = {r.path for r in routes if isinstance(r, APIRoute) and not needs_principal(r)}
    assert len(private) > 100  # the walk really sees the API
    assert open_routes - {"/"} == public - {"/"}
    # the one socket checks the token itself: see the next test
    assert [r.path for r in routes if isinstance(r, APIWebSocketRoute)] == ["/v1/drafts/{draft_id}/live"]


class FakeSocket:
    """Just enough of a WebSocket to see how the live editor answers a token."""

    def __init__(self, token: str) -> None:
        self.headers = {"sec-websocket-protocol": f"dataviv, {token}"}
        self.code: int | None = None

    async def accept(self, subprotocol: str | None = None) -> None: ...

    async def close(self, code: int = 1000, reason: str | None = None) -> None:
        self.code = code


async def test_the_live_editor_socket_checks_the_platform_token(
    sso: AuthService, owner_engine: AsyncEngine
) -> None:
    async def close_code(token: str) -> int | None:
        ws = FakeSocket(token)
        await live.serve(cast(WebSocket, ws), uuid.uuid4())
        return ws.code

    assert await close_code("nobody") == 4401
    good = sso.person("editor")["Authorization"].removeprefix("Bearer ")
    assert await close_code(good) == 4404  # let in, and this draft does not exist
    sso.down = True
    assert await close_code("anyone") == 1013  # the editor tries again


async def test_an_existing_account_is_linked_once_and_never_handed_over(
    client: AsyncClient, sso: AuthService, world: World, owner_engine: AsyncEngine
) -> None:
    email = f"linked-{uuid.uuid4().hex[:6]}@sharma.in"
    uid = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO users (id, firm_id, email, name, role) VALUES (:i, :f, :e, 'L', 'paralegal')"),
            {"i": uid, "f": world.firm_a, "e": email},
        )
    first = sso.person("first", email=email.upper())
    me = (await client.get("/v1/me", headers=first)).json()
    assert (me["user_id"], me["role"], me["firm_id"]) == (str(uid), "paralegal", str(world.firm_a))
    # another platform user who now has that address does not get the account, or a second one
    r = await client.get("/v1/me", headers=sso.person("second", email=email))
    assert r.status_code == 403 and "another platform user" in r.text
    # a switched-off account stays off
    async with owner_engine.begin() as conn:
        await conn.execute(text("UPDATE users SET is_active = false WHERE id = :i"), {"i": uid})
    r = await client.get("/v1/me", headers=first)
    assert r.status_code == 403 and "switched off" in r.text


async def test_settings_decide_who_runs_the_workspace_and_whether_strangers_get_in(
    client: AsyncClient, sso: AuthService, monkeypatch: pytest.MonkeyPatch
) -> None:
    boss, late = sso.person("boss"), sso.person("late")
    assert (await client.get("/v1/me", headers=late)).json()["role"] == "associate"
    roles = f"{sso.info(boss)['email'].upper()}=partner, {sso.info(late)['email']}=admin"
    monkeypatch.setattr(get_settings(), "platform_roles", roles)
    assert (await client.get("/v1/me", headers=boss)).json()["role"] == "partner"
    assert (await client.get("/v1/me", headers=late)).json()["role"] == "admin"  # raised later

    monkeypatch.setattr(get_settings(), "platform_new_user_role", None)
    r = await client.get("/v1/me", headers=sso.person("stranger"))
    assert r.status_code == 403 and "No Dataviv account" in r.text  # never the demo user
    r = await client.get("/v1/me", headers=sso.person("nomail", email=""))
    assert r.status_code == 403 and "no e-mail" in r.text


async def test_the_fallback_form_signs_in_with_the_platform_password(
    client: AsyncClient, sso: AuthService
) -> None:
    h = sso.person("form")
    body = {"email": sso.info(h)["email"], "password": "right-password"}
    r = await client.post("/api/auth/login", json=body)
    assert r.status_code == 200, r.text
    assert {"Authorization": f"Bearer {r.json()['access_token']}"} == h
    r = await client.post("/api/auth/login", json={**body, "password": "wrong"})
    assert r.status_code == 401 and "Incorrect email or password" in r.text
    sso.down = True
    assert (await client.post("/api/auth/login", json=body)).status_code == 503


def test_settings_from_the_compose_file() -> None:
    s = Settings(_env_file=None, platform_new_user_role="", platform_roles="a@x.in=partner, B@x.in = admin")
    assert s.platform_new_user_role is None
    assert (
        s.env == "test"
        and s.dev_auth_enabled
        and not s.model_copy(update={"platform_sso": True}).dev_auth_enabled
    )
    with pytest.raises(ValueError, match="e-mail=role"):
        Settings(_env_file=None, platform_roles="a@x.in=boss")
