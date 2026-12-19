"""Gap C28 and the audit log screen (C15): the hash covers the event time, repeated views are recorded once,
and admins read, filter, page, export and verify the trail."""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import audit
from app.core.audit import GENESIS, verify_chain
from app.core.security import Principal
from app.db.session import tenant_session
from tests.conftest import SeedUser, _user, make_firm


async def fresh_firm(engine: AsyncEngine) -> tuple[uuid.UUID, SeedUser, SeedUser]:
    fid = await make_firm(engine, f"Audit Test {uuid.uuid4().hex[:6]}")
    tag = uuid.uuid4().hex[:6]
    return (
        fid,
        await _user(engine, fid, "admin", f"admin-{tag}@audit.in"),
        await _user(engine, fid, "partner", f"partner-{tag}@audit.in"),
    )


def principal(u: SeedUser) -> Principal:
    return Principal(user_id=u.id, firm_id=u.firm_id, role=u.role, email=u.email)


async def test_new_events_hash_their_time(client: AsyncClient, owner_engine: AsyncEngine) -> None:
    fid, _, partner = await fresh_firm(owner_engine)
    for i in range(2):
        r = await client.post(
            "/v1/matters", json={"title": f"Matter {i}", "client_name": "C"}, headers=partner.headers
        )
        assert r.status_code == 201
    async with tenant_session(fid) as s:
        versions = (await s.execute(text("SELECT DISTINCT hash_version FROM audit_events"))).scalars().all()
        assert versions == [2]
        assert await verify_chain(s, fid)
    # moving an event in time now breaks the chain
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE audit_events SET created_at = created_at - interval '1 day' "
                "WHERE id = (SELECT min(id) FROM audit_events WHERE firm_id = :f)"
            ),
            {"f": fid},
        )
    async with tenant_session(fid) as s:
        assert not await verify_chain(s, fid)


async def test_old_events_without_time_still_verify(owner_engine: AsyncEngine) -> None:
    """A chain written before migration 0019 (version 1) followed by new events verifies as a whole."""
    fid, admin, _ = await fresh_firm(owner_engine)
    payload = {
        "firm_id": str(fid),
        "actor_id": str(admin.id),
        "action": "matter.create",
        "object_type": "matter",
        "object_id": None,
        "matter_id": None,
        "detail": {"title": "Old"},
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    old_hash = hashlib.sha256((GENESIS + canonical).encode()).hexdigest()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO audit_events (firm_id, actor_id, action, object_type, detail, prev_hash, hash) "
                "VALUES (:f, :a, 'matter.create', 'matter', CAST(:d AS jsonb), :p, :h)"
            ),
            {"f": fid, "a": admin.id, "d": json.dumps({"title": "Old"}), "p": GENESIS, "h": old_hash},
        )
    async with tenant_session(fid) as s:
        await audit.record(s, principal(admin), "user.role_change", "user", admin.id, detail={"to": "admin"})
    async with tenant_session(fid) as s:
        assert await verify_chain(s, fid)
        ok, checked, bad = await audit.check_chain(s, fid)
        assert (ok, checked, bad) == (True, 2, None)


async def test_repeated_views_are_recorded_once(owner_engine: AsyncEngine) -> None:
    fid, admin, _ = await fresh_firm(owner_engine)
    p = principal(admin)
    async with tenant_session(fid) as s:
        first = await audit.record(s, p, "insights.view", "firm", fid, dedupe_minutes=30)
        again = await audit.record(s, p, "insights.view", "firm", fid, dedupe_minutes=30)
        other = await audit.record(s, p, "insights.view", "matter", uuid.uuid4(), dedupe_minutes=30)
        plain = await audit.record(s, p, "insights.view", "firm", fid)  # without the option: always recorded
    assert again.id == first.id and other.id != first.id and plain.id != first.id
    # older than the window: recorded again
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE audit_events SET created_at = :t WHERE firm_id = :f"),
            {"t": datetime.now(UTC) - timedelta(minutes=31), "f": fid},
        )
    async with tenant_session(fid) as s:
        later = await audit.record(s, p, "insights.view", "firm", fid, dedupe_minutes=30)
        n = await s.scalar(text("SELECT count(*) FROM audit_events WHERE action = 'insights.view'"))
    assert later.id != plain.id and n == 4


async def test_admin_reads_filters_pages_and_exports_the_log(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    _, admin, partner = await fresh_firm(owner_engine)
    ids = []
    for i in range(5):
        r = await client.post(
            "/v1/matters", json={"title": f"Matter {i}", "client_name": "C"}, headers=partner.headers
        )
        ids.append(r.json()["id"])
    h = admin.headers
    assert (await client.get("/v1/admin/audit", headers=partner.headers)).status_code == 403

    page = (await client.get("/v1/admin/audit", params={"action": "matter.", "limit": 2}, headers=h)).json()
    assert [e["matter_id"] for e in page["events"]] == [ids[4], ids[3]]
    assert page["events"][0]["actor_name"] == partner.email.split("@")[0]
    assert page["events"][0]["matter_title"] == "Matter 4"
    nxt = (
        await client.get(
            "/v1/admin/audit",
            params={"action": "matter.", "limit": 2, "before_id": page["next_before_id"]},
            headers=h,
        )
    ).json()
    assert [e["matter_id"] for e in nxt["events"]] == [ids[2], ids[1]]
    last = (
        await client.get(
            "/v1/admin/audit",
            params={"action": "matter.", "limit": 2, "before_id": nxt["next_before_id"]},
            headers=h,
        )
    ).json()
    assert [e["matter_id"] for e in last["events"]] == [ids[0]] and last["next_before_id"] is None

    by_person = (await client.get("/v1/admin/audit", params={"actor_id": str(admin.id)}, headers=h)).json()
    assert {e["action"] for e in by_person["events"]} == {"audit.view"}  # viewing the log is recorded, once
    assert len(by_person["events"]) == 1
    one = (await client.get("/v1/admin/audit", params={"matter_id": ids[2]}, headers=h)).json()
    assert [e["matter_id"] for e in one["events"]] == [ids[2]]
    tomorrow = (datetime.now(UTC) + timedelta(days=2)).date().isoformat()
    none = (await client.get("/v1/admin/audit", params={"since": tomorrow}, headers=h)).json()
    assert none["events"] == []

    facets = (await client.get("/v1/admin/audit/facets", headers=h)).json()
    assert "matter.create" in facets["actions"] and "matter" in facets["object_types"]
    check = (await client.get("/v1/admin/audit/verify", headers=h)).json()
    assert check["intact"] is True and check["checked"] >= 6
    csv = await client.get("/v1/admin/audit/export", params={"action": "matter.create"}, headers=h)
    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    assert csv.text.count("matter.create") == 5 and "Matter 3" in csv.text
