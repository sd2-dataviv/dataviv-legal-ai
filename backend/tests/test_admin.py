"""Gaps C15, C20, C21, C22: matter editing and closing, member changes, walls lifted, firm administration."""

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import get_settings
from app.db.session import tenant_session
from tests.conftest import SeedUser, World, _user, make_firm


async def matter(client: AsyncClient, lead: SeedUser, title: str = "Rao v Union of India") -> dict[str, Any]:
    r = await client.post(
        "/v1/matters",
        json={"title": f"{title} {uuid.uuid4().hex[:4]}", "client_name": "Rao"},
        headers=lead.headers,
    )
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


async def add(client: AsyncClient, mid: str, by: SeedUser, who: SeedUser, role: str = "member") -> Any:
    return await client.post(
        f"/v1/matters/{mid}/members", json={"user_id": str(who.id), "matter_role": role}, headers=by.headers
    )


async def events(firm_id: uuid.UUID, action: str) -> list[dict[str, Any]]:
    async with tenant_session(firm_id) as s:
        rows = await s.execute(
            text("SELECT object_id, detail FROM audit_events WHERE action = :a ORDER BY id"), {"a": action}
        )
        return [{"object_id": r[0], "detail": r[1]} for r in rows]


@pytest.fixture
async def firm(owner_engine: AsyncEngine) -> dict[str, SeedUser]:
    """A firm of its own, so role changes and switched-off accounts never touch the shared world."""
    fid = await make_firm(owner_engine, f"Admin Test {uuid.uuid4().hex[:6]}")
    tag = uuid.uuid4().hex[:6]
    people = {}
    for role in ("partner", "associate", "junior", "paralegal", "admin", "client"):
        people[role] = await _user(owner_engine, fid, role, f"{role}-{tag}@admin-test.in")  # type: ignore[arg-type]
    return people


# --------------------------------------------------------------------------- C22: edit, close, reopen


async def test_lead_edits_matter_details_and_it_is_audited(client: AsyncClient, world: World) -> None:
    m = await matter(client, world.partner_a)
    await add(client, m["id"], world.partner_a, world.associate_a)
    r = await client.patch(
        f"/v1/matters/{m['id']}",
        json={"title": "Rao v Union of India (W.P. 123/2026)", "forum": "Delhi High Court", "cnr": None},
        headers=world.partner_a.headers,
    )
    assert r.status_code == 200, r.text
    assert (r.json()["title"], r.json()["forum"], r.json()["my_role"]) == (
        "Rao v Union of India (W.P. 123/2026)",
        "Delhi High Court",
        "lead",
    )
    changed = [e for e in await events(world.firm_a, "matter.update") if e["object_id"] == m["id"]]
    assert changed[-1]["detail"]["changes"]["forum"] == {"from": None, "to": "Delhi High Court"}

    # a member is not a manager; bad CNR and an empty title are refused
    r = await client.patch(
        f"/v1/matters/{m['id']}", json={"title": "Mine now"}, headers=world.associate_a.headers
    )
    assert r.status_code == 403
    r = await client.patch(f"/v1/matters/{m['id']}", json={"cnr": "123"}, headers=world.partner_a.headers)
    assert r.status_code == 422
    r = await client.patch(f"/v1/matters/{m['id']}", json={"title": None}, headers=world.partner_a.headers)
    assert r.status_code == 422
    # someone off the matter does not learn that it exists
    r = await client.patch(f"/v1/matters/{m['id']}", json={"title": "x" * 5}, headers=world.partner_b.headers)
    assert r.status_code == 404


async def test_closed_matter_is_read_only_until_reopened(client: AsyncClient, world: World) -> None:
    m = await matter(client, world.partner_a)
    mid = m["id"]
    await add(client, mid, world.partner_a, world.associate_a)
    r = await client.post(
        f"/v1/matters/{mid}/close", json={"note": "Disposed of"}, headers=world.associate_a.headers
    )
    assert r.status_code == 403  # members do not close matters
    r = await client.post(
        f"/v1/matters/{mid}/close", json={"note": "Disposed of"}, headers=world.partner_a.headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "closed" and r.json()["closed_at"]
    assert (
        await client.post(f"/v1/matters/{mid}/close", json={}, headers=world.partner_a.headers)
    ).status_code == 409

    # still readable
    assert (await client.get(f"/v1/matters/{mid}", headers=world.associate_a.headers)).json()[
        "status"
    ] == "closed"
    # but no new work: uploads, drafts and detail changes are refused in plain words
    up = await client.post(
        f"/v1/matters/{mid}/documents",
        files=[("files", ("note.txt", b"A short note about the hearing.", "text/plain"))],
        headers=world.associate_a.headers,
    )
    assert up.status_code == 409, up.text
    assert "closed" in up.json()["detail"]
    d = await client.post(
        f"/v1/matters/{mid}/drafts", json={"title": "Reply"}, headers=world.associate_a.headers
    )
    assert d.status_code == 409, d.text
    assert "closed" in d.json()["detail"]
    r = await client.patch(f"/v1/matters/{mid}", json={"title": "Renamed"}, headers=world.partner_a.headers)
    assert r.status_code == 409

    r = await client.post(f"/v1/matters/{mid}/reopen", headers=world.partner_a.headers)
    assert r.status_code == 200 and r.json()["status"] == "open" and r.json()["closed_at"] is None
    d = await client.post(
        f"/v1/matters/{mid}/drafts", json={"title": "Reply"}, headers=world.associate_a.headers
    )
    assert d.status_code == 201, d.text
    acts = [e["detail"] for e in await events(world.firm_a, "matter.close") if e["object_id"] == mid]
    assert acts == [{"from_status": "open", "note": "Disposed of"}]
    assert [e for e in await events(world.firm_a, "matter.reopen") if e["object_id"] == mid]


async def test_admin_closes_a_matter_without_seeing_it(client: AsyncClient, world: World) -> None:
    m = await matter(client, world.partner_a)
    r = await client.post(f"/v1/matters/{m['id']}/close", json={}, headers=world.admin_a.headers)
    assert r.status_code == 200 and r.json()["my_role"] is None
    assert (await client.get(f"/v1/matters/{m['id']}", headers=world.admin_a.headers)).status_code == 404
    r = await client.post(f"/v1/matters/{m['id']}/reopen", headers=world.admin_a.headers)
    assert r.status_code == 200
    # another firm's admin cannot
    other_admin = await client.post(f"/v1/matters/{m['id']}/close", json={}, headers=world.partner_b.headers)
    assert other_admin.status_code == 404


# --------------------------------------------------------------------------- C15: members and walls


async def test_change_and_remove_members_keeps_a_lead(client: AsyncClient, world: World) -> None:
    m = await matter(client, world.partner_a)
    mid = m["id"]
    assert (await add(client, mid, world.partner_a, world.associate_a)).status_code == 201
    base = f"/v1/matters/{mid}/members"

    # the only lead cannot step down or be removed
    r = await client.patch(
        f"{base}/{world.partner_a.id}", json={"matter_role": "member"}, headers=world.partner_a.headers
    )
    assert r.status_code == 409 and "lead" in r.json()["detail"]
    assert (
        await client.delete(f"{base}/{world.partner_a.id}", headers=world.partner_a.headers)
    ).status_code == 409

    # members cannot change others; the lead can
    r = await client.patch(
        f"{base}/{world.associate_a.id}", json={"matter_role": "viewer"}, headers=world.associate_a.headers
    )
    assert r.status_code == 403
    r = await client.patch(
        f"{base}/{world.associate_a.id}", json={"matter_role": "lead"}, headers=world.partner_a.headers
    )
    assert r.status_code == 200 and r.json()["matter_role"] == "lead"
    # with two leads, one may step down
    r = await client.patch(
        f"{base}/{world.partner_a.id}", json={"matter_role": "partner"}, headers=world.partner_a.headers
    )
    assert r.status_code == 200
    assert (
        await client.delete(f"{base}/{world.partner_a.id}", headers=world.associate_a.headers)
    ).status_code == 204
    assert (await client.get(f"/v1/matters/{mid}", headers=world.partner_a.headers)).status_code == 404
    assert (
        await client.delete(f"{base}/{world.partner_b.id}", headers=world.associate_a.headers)
    ).status_code == 404

    changes = [
        e["detail"] for e in await events(world.firm_a, "matter.member_change") if e["object_id"] == mid
    ]
    assert {"user_id": str(world.associate_a.id), "from": "member", "to": "lead"} in changes
    removed = [
        e["detail"] for e in await events(world.firm_a, "matter.member_remove") if e["object_id"] == mid
    ]
    assert removed == [{"user_id": str(world.partner_a.id), "role": "partner"}]


async def test_admin_lifts_a_wall_and_the_person_can_be_added_again(
    client: AsyncClient, world: World
) -> None:
    m = await matter(client, world.partner_a)
    mid = m["id"]
    await add(client, mid, world.partner_a, world.associate_a)
    r = await client.post(
        f"/v1/matters/{mid}/walls",
        json={"user_id": str(world.associate_a.id), "reason": "Acted for the respondent"},
        headers=world.admin_a.headers,
    )
    assert r.status_code == 201
    again = await client.post(
        f"/v1/matters/{mid}/walls",
        json={"user_id": str(world.associate_a.id), "reason": "Acted for the respondent"},
        headers=world.admin_a.headers,
    )
    assert again.status_code == 409
    lift = f"/v1/matters/{mid}/walls/{world.associate_a.id}/lift"
    body = {"reason": "Conflict cleared by the risk team"}
    assert (await client.post(lift, json=body, headers=world.partner_a.headers)).status_code == 403
    assert (await client.post(lift, json=body, headers=world.admin_a.headers)).status_code == 204
    assert (await client.post(lift, json=body, headers=world.admin_a.headers)).status_code == 404
    # not a member again by itself, but may be added
    assert (await client.get(f"/v1/matters/{mid}", headers=world.associate_a.headers)).status_code == 404
    assert (await add(client, mid, world.partner_a, world.associate_a)).status_code == 201
    lifted = [e["detail"] for e in await events(world.firm_a, "matter.wall_lift") if e["object_id"] == mid]
    assert lifted[0]["reason"] == "Conflict cleared by the risk team"
    assert lifted[0]["wall"]["reason"] == "Acted for the respondent"


# --------------------------------------------------------------------------- C20, C21: who may sit on a matter


async def test_clients_are_never_matter_members(
    client: AsyncClient, firm: dict[str, SeedUser], owner_engine: AsyncEngine
) -> None:
    m = await matter(client, firm["partner"])
    r = await add(client, m["id"], firm["partner"], firm["client"], "viewer")
    assert r.status_code == 422 and "client" in r.json()["detail"]
    # the database refuses it too, whatever code path tries
    with pytest.raises(Exception, match="client cannot be a member"):
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO matter_members (matter_id, user_id, firm_id, matter_role) "
                    "VALUES (:m, :u, :f, 'viewer')"
                ),
                {"m": m["id"], "u": firm["client"].id, "f": firm["client"].firm_id},
            )
    # and a client never acts on a matter, even if old data made them a member
    await _force_member(owner_engine, m["id"], firm["client"], "member")
    assert (await client.get(f"/v1/matters/{m['id']}", headers=firm["client"].headers)).status_code == 404
    assert (await client.get("/v1/matters", headers=firm["client"].headers)).json() == []
    drafts = await client.get(f"/v1/matters/{m['id']}/drafts", headers=firm["client"].headers)
    assert drafts.status_code == 404


async def _force_member(engine: AsyncEngine, mid: str, who: SeedUser, role: str) -> None:
    """Old data from before migration 0019: write the row with the membership rule switched off."""
    async with engine.begin() as conn:
        await conn.execute(text("ALTER TABLE matter_members DISABLE TRIGGER matter_members_guard"))
        await conn.execute(
            text(
                "INSERT INTO matter_members (matter_id, user_id, firm_id, matter_role) VALUES (:m, :u, :f, :r)"
            ),
            {"m": mid, "u": who.id, "f": who.firm_id, "r": role},
        )
        await conn.execute(text("ALTER TABLE matter_members ENABLE TRIGGER matter_members_guard"))


async def test_paralegals_and_juniors_never_lead_or_approve(
    client: AsyncClient, firm: dict[str, SeedUser], owner_engine: AsyncEngine
) -> None:
    lead = firm["partner"]
    m = await matter(client, lead)
    mid = m["id"]
    for who in ("paralegal", "junior"):
        for role in ("lead", "partner"):
            r = await add(client, mid, lead, firm[who], role)
            assert r.status_code == 422, r.text
            assert "approve" in r.json()["detail"]
    assert (await add(client, mid, lead, firm["paralegal"], "member")).status_code == 201
    r = await client.patch(
        f"/v1/matters/{mid}/members/{firm['paralegal'].id}",
        json={"matter_role": "lead"},
        headers=lead.headers,
    )
    assert r.status_code == 422

    # Old data that says a junior is lead: they act as a member, so they cannot be chosen to approve a draft
    await _force_member(owner_engine, mid, firm["junior"], "lead")
    seen = await client.get(f"/v1/matters/{mid}", headers=firm["junior"].headers)
    assert seen.json()["my_role"] == "member"
    await add(client, mid, lead, firm["associate"], "member")
    d = await client.post(
        f"/v1/matters/{mid}/drafts",
        json={"title": "Notice", "content": "Take notice."},
        headers=firm["associate"].headers,
    )
    assert d.status_code == 201, d.text
    r = await client.post(
        f"/v1/drafts/{d.json()['id']}/review",
        json={"reviewer_id": str(firm["junior"].id)},
        headers=firm["associate"].headers,
    )
    assert r.status_code == 422, r.text
    assert (await add(client, mid, lead, firm["admin"], "partner")).status_code == 201


# --------------------------------------------------------------------------- C15: firm administration


async def test_only_admins_reach_the_admin_endpoints(client: AsyncClient, world: World) -> None:
    for path in ("/v1/admin/users", "/v1/admin/matters", "/v1/admin/audit", "/v1/admin/deployment"):
        assert (await client.get(path, headers=world.partner_a.headers)).status_code == 403, path
    r = await client.patch(
        f"/v1/admin/users/{world.associate_a.id}", json={"role": "partner"}, headers=world.partner_a.headers
    )
    assert r.status_code == 403


async def test_admin_changes_roles_and_switches_accounts_off(
    client: AsyncClient, firm: dict[str, SeedUser], monkeypatch: pytest.MonkeyPatch
) -> None:
    admin, assoc = firm["admin"], firm["associate"]
    users = (await client.get("/v1/admin/users", headers=admin.headers)).json()
    assert {u["email"] for u in users} == {u.email for u in firm.values()}
    row = next(u for u in users if u["id"] == str(assoc.id))
    assert (row["role"], row["is_active"], row["role_fixed"], row["matters"]) == ("associate", True, False, 0)

    # a new role applies to the very next request, even with a token issued before the change
    r = await client.patch(f"/v1/admin/users/{assoc.id}", json={"role": "partner"}, headers=admin.headers)
    assert r.status_code == 200 and r.json()["role"] == "partner"
    assert (await client.get("/v1/me", headers=assoc.headers)).json()["role"] == "partner"

    # switched off: refused on every request until switched on again
    r = await client.patch(f"/v1/admin/users/{assoc.id}", json={"is_active": False}, headers=admin.headers)
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert (await client.get("/v1/me", headers=assoc.headers)).status_code == 403
    r = await client.patch(f"/v1/admin/users/{assoc.id}", json={"is_active": True}, headers=admin.headers)
    assert (await client.get("/v1/me", headers=assoc.headers)).status_code == 200

    # admins cannot lock themselves out, and the firm keeps an admin
    r = await client.patch(f"/v1/admin/users/{admin.id}", json={"role": "partner"}, headers=admin.headers)
    assert r.status_code == 409
    r = await client.patch(f"/v1/admin/users/{admin.id}", json={"is_active": False}, headers=admin.headers)
    assert r.status_code == 409

    # a role the deployment sets cannot be changed here
    monkeypatch.setattr(get_settings(), "platform_roles", f"{assoc.email}=partner")
    r = await client.patch(f"/v1/admin/users/{assoc.id}", json={"role": "associate"}, headers=admin.headers)
    assert r.status_code == 409 and "DATAVIV_PLATFORM_ROLES" in r.json()["detail"]
    assert next(
        u
        for u in (await client.get("/v1/admin/users", headers=admin.headers)).json()
        if u["id"] == str(assoc.id)
    )["role_fixed"]
    monkeypatch.setattr(get_settings(), "platform_roles", "")

    # a lead cannot become a paralegal, nor a member a client, until their matter roles change
    m = await matter(client, firm["partner"])
    r = await client.patch(
        f"/v1/admin/users/{firm['partner'].id}", json={"role": "paralegal"}, headers=admin.headers
    )
    assert r.status_code == 409 and m["title"] in r.json()["detail"]
    r = await client.patch(
        f"/v1/admin/users/{firm['partner'].id}", json={"role": "client"}, headers=admin.headers
    )
    assert r.status_code == 409

    async with tenant_session(admin.firm_id) as s:
        acts = (
            (
                await s.execute(
                    text("SELECT action FROM audit_events WHERE object_id = :u ORDER BY id"),
                    {"u": str(assoc.id)},
                )
            )
            .scalars()
            .all()
        )
    assert acts == ["user.role_change", "user.deactivate", "user.reactivate"]


async def test_admin_matters_list_shows_leads_and_walls(
    client: AsyncClient, firm: dict[str, SeedUser]
) -> None:
    m = await matter(client, firm["partner"], "Lotus v Zenith")
    await add(client, m["id"], firm["partner"], firm["associate"])
    r = await client.post(
        f"/v1/matters/{m['id']}/walls",
        json={"user_id": str(firm["junior"].id), "reason": "Related to the other side"},
        headers=firm["admin"].headers,
    )
    assert r.status_code == 201
    rows = (await client.get("/v1/admin/matters", headers=firm["admin"].headers)).json()
    row = next(x for x in rows if x["id"] == m["id"])
    assert row["leads"] == [firm["partner"].email.split("@")[0]] and row["members"] == 2
    assert [w["reason"] for w in row["walls"]] == ["Related to the other side"]


async def test_deployment_says_where_the_ai_runs(
    client: AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "llm_backend", "instaviv")
    d = (await client.get("/v1/admin/deployment", headers=world.admin_a.headers)).json()
    assert (
        d["ai"]["leaves_office"] is True and "INSTAVIV" in d["ai"]["where"] and "14 of 18" in d["ai"]["note"]
    )
    monkeypatch.setattr(s, "llm_backend", "ollama")
    monkeypatch.setattr(s, "ollama_url", "http://192.168.0.84:11434")
    d = (await client.get("/v1/admin/deployment", headers=world.admin_a.headers)).json()
    assert d["ai"]["leaves_office"] is False and "in the office" in d["ai"]["where"]
    assert d["simulated_signing"] is True and d["esign"] == "test"  # tests run in test mode
    assert "INSTAVIV_API_KEY" not in str(d) and "secret" not in str(d).lower()
