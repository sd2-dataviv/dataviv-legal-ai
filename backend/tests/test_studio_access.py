"""Drafting studio: who sees a document (gap C1) and saving hand edits safely (gap B12). End to end against
PostgreSQL with the offline model."""

import uuid
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.llm import use_backend
from tests.conftest import SeedUser, World, _user
from tests.test_studio_api import ScriptedBackend, generate, nda, share_with


async def add_member(client: AsyncClient, world: World, matter_id: str, user: SeedUser, role: str) -> None:
    r = await client.post(
        f"/v1/matters/{matter_id}/members",
        json={"user_id": str(user.id), "matter_role": role},
        headers=world.partner_a.headers,
    )
    assert r.status_code == 201, r.text


async def colleague(owner_engine: AsyncEngine, world: World, role: str = "associate") -> SeedUser:
    return await _user(owner_engine, world.firm_a, role, f"{role}-{uuid.uuid4().hex[:6]}@sharma.in")  # type: ignore[arg-type]


async def matter_doc(client: AsyncClient, world: World, matter_id: str) -> dict[str, Any]:
    with use_backend(ScriptedBackend()):
        return await generate(
            client, world.partner_a.headers, {**nda(uuid.uuid4().hex[:8]), "matter_id": matter_id}
        )


async def test_a_matter_document_follows_the_matter(
    client: AsyncClient, world: World, new_matter: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    mid = str(new_matter["id"])
    doc = await matter_doc(client, world, mid)
    assert doc["matter_id"] == mid and doc["matter_title"] == new_matter["title"]
    assert doc["can_edit"] and doc["can_manage"] and doc["owner"]["id"] == str(world.partner_a.id)
    url = f"/v1/studio/documents/{doc['id']}"

    member, viewer, outsider, walled = [await colleague(owner_engine, world) for _ in range(4)]
    await add_member(client, world, mid, member, "member")
    await add_member(client, world, mid, viewer, "viewer")
    await add_member(client, world, mid, walled, "member")
    r = await client.post(
        f"/v1/matters/{mid}/walls",
        json={"user_id": str(walled.id), "reason": "Acted for the other side"},
        headers=world.admin_a.headers,
    )
    assert r.status_code == 201, r.text

    # Members read and edit; viewers only read; outsiders, walled people, paralegals and admins who are not on
    # the matter see nothing at all
    got = (await client.get(url, headers=member.headers)).json()
    assert got["can_edit"] and not got["can_manage"]
    r = await client.patch(
        url, json={"content": got["content"] + "\nAdded.", "base_version": 1}, headers=member.headers
    )
    assert r.status_code == 200, r.text
    assert (await client.get(url, headers=viewer.headers)).json()["can_edit"] is False
    r = await client.patch(url, json={"title": "Viewer rename"}, headers=viewer.headers)
    assert r.status_code == 403
    for nobody in (outsider, walled, world.paralegal_a, world.admin_a):
        assert (await client.get(url, headers=nobody.headers)).status_code == 404
        listed = (await client.get("/v1/studio/documents?limit=200", headers=nobody.headers)).json()
        assert doc["id"] not in {d["id"] for d in listed}
        r = await client.post(
            "/v1/clauses/check",
            json={"text": "x", "playbook_id": str(uuid.uuid4()), "studio_document_id": doc["id"]},
            headers=nobody.headers,
        )
        assert r.status_code == 404
    listed = (await client.get(f"/v1/studio/documents?matter_id={mid}", headers=member.headers)).json()
    assert [d["id"] for d in listed] == [doc["id"]]
    # A matter's documents are shared through the matter, not one by one
    r = await client.put(
        f"{url}/shares/{outsider.id}", json={"access": "view"}, headers=world.partner_a.headers
    )
    assert r.status_code == 422
    # Only an editor on the matter can file a document under it
    with use_backend(ScriptedBackend()):
        r = await client.post(
            "/v1/studio/documents", json={**nda("v"), "matter_id": mid}, headers=viewer.headers
        )
        assert r.status_code == 403
        r = await client.post(
            "/v1/studio/documents", json={**nda("o"), "matter_id": mid}, headers=outsider.headers
        )
        assert r.status_code == 404
    async with owner_engine.connect() as conn:
        denied = await conn.scalar(
            text(
                "SELECT count(*) FROM audit_events WHERE action = 'studio.access_denied' AND object_id = :d"
            ),
            {"d": doc["id"]},
        )
    assert denied and denied >= 1


async def test_a_document_without_a_matter_is_private_until_shared(
    client: AsyncClient, world: World, owner_engine: AsyncEngine, new_matter: dict[str, Any]
) -> None:
    with use_backend(ScriptedBackend()):
        doc = await generate(client, world.associate_a.headers, nda(uuid.uuid4().hex[:8]))
    url = f"/v1/studio/documents/{doc['id']}"
    other = await colleague(owner_engine, world)
    for nobody in (other, world.partner_a, world.admin_a, world.paralegal_a):
        assert (await client.get(url, headers=nobody.headers)).status_code == 404

    await share_with(client, world.associate_a.headers, doc["id"], other.id, "view")
    seen = (await client.get(url, headers=other.headers)).json()
    assert seen["shared"] and not seen["can_edit"]
    assert (await client.patch(url, json={"title": "x"}, headers=other.headers)).status_code == 403
    r = await client.put(
        f"{url}/shares/{world.paralegal_a.id}", json={"access": "view"}, headers=other.headers
    )
    assert r.status_code == 403  # only the owner shares
    await share_with(client, world.associate_a.headers, doc["id"], other.id, "edit")
    assert (await client.get(url, headers=other.headers)).json()["can_edit"]
    shares = (await client.get(f"{url}/shares", headers=world.associate_a.headers)).json()
    assert [(s["user"]["id"], s["access"]) for s in shares] == [(str(other.id), "edit")]
    # Someone may leave a share; then they no longer see it
    assert (await client.delete(f"{url}/shares/{other.id}", headers=other.headers)).status_code == 204
    assert (await client.get(url, headers=other.headers)).status_code == 404

    # Moving it into a matter hands access to the matter's members (and ends the shares)
    await share_with(client, world.associate_a.headers, doc["id"], other.id, "edit")
    mid = str(new_matter["id"])
    r = await client.patch(url, json={"matter_id": mid}, headers=world.associate_a.headers)
    assert r.status_code == 404  # the associate is not on the matter
    await add_member(client, world, mid, world.associate_a, "member")
    r = await client.patch(url, json={"matter_id": mid}, headers=world.associate_a.headers)
    assert r.status_code == 200 and r.json()["matter_id"] == mid
    assert (await client.get(url, headers=other.headers)).status_code == 404
    assert (await client.get(url, headers=world.partner_a.headers)).status_code == 200  # the matter's lead


async def test_saving_keeps_versions_and_refuses_a_stale_save(
    client: AsyncClient, world: World, owner_engine: AsyncEngine
) -> None:
    with use_backend(ScriptedBackend()):
        doc = await generate(client, world.associate_a.headers, nda(uuid.uuid4().hex[:8]))
    url = f"/v1/studio/documents/{doc['id']}"
    other = await colleague(owner_engine, world)
    await share_with(client, world.associate_a.headers, doc["id"], other.id, "edit")
    assert doc["edit_version"] == 1
    original = doc["content"]

    # Both open version 1. The colleague saves first.
    theirs = original.replace("[date of execution]", "1 December 2026")
    r = await client.patch(url, json={"content": theirs, "base_version": 1}, headers=other.headers)
    assert r.status_code == 200 and r.json()["edit_version"] == 2
    assert r.json()["edited_by"]["id"] == str(other.id)

    # The author's save from version 1 is refused, with who saved and when; nothing changes
    mine = original.replace("Mumbai", "Pune")
    r = await client.patch(url, json={"content": mine, "base_version": 1}, headers=world.associate_a.headers)
    assert r.status_code == 409, r.text
    body = r.json()
    assert (
        body["current"]["edit_version"] == 2
        and body["current"]["edited_by"]["name"] == other.email.split("@")[0]
    )
    assert body["current"]["edited_at"] and "saved a newer version" in body["detail"]
    assert (await client.get(url, headers=world.associate_a.headers)).json()["content"] == theirs

    # "View theirs", then "keep mine" (save on top)
    assert (await client.get(f"{url}/saves/2", headers=world.associate_a.headers)).json()["content"] == theirs
    r = await client.patch(
        url, json={"content": mine, "base_version": 1, "force": True}, headers=world.associate_a.headers
    )
    assert r.status_code == 200 and r.json()["edit_version"] == 3 and r.json()["content"] == mine

    saves = (await client.get(f"{url}/saves", headers=other.headers)).json()
    assert [(s["version_no"], s["note"], s["current"]) for s in saves] == [
        (3, "Edited", True),
        (2, "Edited", False),
        (1, "As written", False),
    ]
    assert (await client.get(f"{url}/saves/1", headers=other.headers)).json()["content"] == original

    # Restore version 2 ("take theirs"): a new version, nothing lost
    r = await client.post(
        f"{url}/saves/2/restore", json={"base_version": 3}, headers=world.associate_a.headers
    )
    assert r.status_code == 200 and r.json()["edit_version"] == 4 and r.json()["content"] == theirs
    r = await client.post(f"{url}/saves/1/restore", json={"base_version": 3}, headers=other.headers)
    assert r.status_code == 409  # stale again
    # A rename is not a new version of the text, and needs no base version
    r = await client.patch(url, json={"title": "NDA (signed copy)"}, headers=other.headers)
    assert r.status_code == 200 and r.json()["edit_version"] == 4
    # Viewers cannot restore
    await share_with(client, world.associate_a.headers, doc["id"], other.id, "view")
    r = await client.post(f"{url}/saves/1/restore", json={"base_version": 4}, headers=other.headers)
    assert r.status_code == 403

    async with owner_engine.connect() as conn:
        actions = (
            await conn.scalars(
                text("SELECT action FROM audit_events WHERE object_id = :d ORDER BY id"), {"d": doc["id"]}
            )
        ).all()
    assert actions.count("studio.update") == 3 and "studio.restore" in actions
