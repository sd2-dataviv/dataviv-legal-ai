"""Gap C27 (ADR-020): live co-editing with more than one API process. Two hubs stand for two processes in one
test; they share changes through PostgreSQL LISTEN/NOTIFY and the draft_live_updates table. A browser is on one
"process" (a real WebSocket), and a connection on the other."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from httpx import AsyncClient
from pycrdt import Doc, Text, create_update_message

from app.db.session import tenant_session
from app.modules.drafts import live
from app.modules.drafts.models import Draft
from tests.conftest import World
from tests.test_drafts_api import create, team
from tests.test_live_drafts import browser


class Elsewhere:
    """Someone whose browser is connected to the other API process."""

    def __init__(self, user_id: uuid.UUID, can_edit: bool = True) -> None:
        self.user_id = user_id
        self.can_edit = can_edit
        self.sent: list[bytes] = []
        self.closed: int | None = None

    async def send(self, data: bytes) -> None:
        self.sent.append(data)

    async def close(self, code: int, reason: str) -> None:
        self.closed = code

    def events(self) -> list[dict[str, Any]]:
        out = []
        for m in self.sent:
            if m[0] == live.MSG_APP:
                out.append(json.loads(m[2:] if m[1] < 128 else m[3:]))
        return out


async def until(check: Callable[[], bool], what: str, seconds: float = 6.0) -> None:
    for _ in range(int(seconds / 0.05)):
        if check():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


@pytest.fixture
async def other_process(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[live.Hub]:
    await live.reset()
    monkeypatch.setattr(live.hub, "_relay_setting", True)  # this process relays too
    other = live.Hub(relay=True)
    yield other
    await other.reset()
    await other.close()
    await live.reset()
    await live.hub.close()


async def typed(room: live.Room, at_end: str) -> bytes:
    """A y-websocket update message that appends text, as a browser would send it."""
    doc: Any = Doc()
    doc.apply_update(room.doc.get_update())
    text = doc.get("content", type=Text)
    before = doc.get_state()
    text.insert(len(str(text).encode()), at_end)
    return create_update_message(doc.get_update(before))


async def test_two_api_processes_share_one_live_draft(
    client: AsyncClient, world: World, new_matter: dict[str, Any], other_process: live.Hub
) -> None:
    mid = await team(client, world, new_matter)
    d = await create(client, mid, world.associate_a.headers, title="Notice", content="Take notice.")
    did = d["id"]
    async with browser(did, world.associate_a) as rohan:  # on this process
        async with tenant_session(world.firm_a) as db:
            draft = await db.get(Draft, uuid.UUID(did))
            assert draft is not None
            room_b = await other_process.room_for(db, draft)
        assert room_b is not None and room_b.value() == "Take notice."
        asha = Elsewhere(world.partner_a.id)
        await room_b.join(asha)

        # Rohan types on this process; the other process, and Asha there, see it
        await rohan.insert(0, "WITHOUT PREJUDICE\n")
        await rohan.pump()
        await until(
            lambda: room_b.value() == "WITHOUT PREJUDICE\nTake notice.", "typing to reach the other process"
        )
        assert any(m[0] == 0 for m in asha.sent[2:])  # the update was passed on to Asha's browser

        # Asha types over there; Rohan's browser here receives it
        await room_b.handle(asha, await typed(room_b, " Regards, Asha"))
        for _ in range(60):
            await rohan.pump(0.1)
            if rohan.value().endswith("Regards, Asha"):
                break
        assert rohan.value() == "WITHOUT PREJUDICE\nTake notice. Regards, Asha" == room_b.value()

        # Saving a version here credits both people and clears the other process's list as well
        r = await client.post(f"/v1/drafts/{did}/live/save", json={}, headers=world.associate_a.headers)
        assert r.status_code == 201, r.text
        assert {p["name"] for p in r.json()["contributors"]} == {"associate", "partner"}
        await until(lambda: not room_b.contributors, "the other process to forget the contributors")
        await until(lambda: any(e.get("what") == "version" for e in asha.events()), "the 'changed' event")

        # Asking for approval here locks the copy over there too: Asha's next keystroke is refused
        r = await client.post(
            f"/v1/drafts/{did}/review",
            json={"reviewer_ids": [str(world.partner_a.id)]},
            headers=world.associate_a.headers,
        )
        assert r.status_code == 200, r.text
        await until(lambda: room_b.locked, "the lock to reach the other process")
        assert {"type": "status", "status": "in_review", "locked": True} in asha.events()
        await room_b.handle(asha, await typed(room_b, " (late)"))
        assert asha.closed == live.CLOSE_LOCKED and "(late)" not in room_b.value()

    # Both processes saved what they hold; a third, starting fresh, has every change
    await live.flush_all()
    await other_process.flush_all()
    third = live.Hub(relay=True)
    async with tenant_session(world.firm_a) as db:
        draft = await db.get(Draft, uuid.UUID(did))
        assert draft is not None
        room_c = await third.room_for(db, draft)
    assert room_c is not None and room_c.value() == "WITHOUT PREJUDICE\nTake notice. Regards, Asha"
    await third.reset()
    await third.close()


async def test_one_process_without_the_relay_writes_nothing_to_share(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    await live.reset()
    assert live.hub.relay is False  # the default: one process, exactly as before
    mid = await team(client, world, new_matter)
    d = await create(client, mid, world.associate_a.headers, title="Memo", content="One.")
    async with browser(d["id"], world.associate_a) as rohan:
        await rohan.insert(0, "Draft: ")
        await rohan.pump()
    await live.flush_all()
    async with tenant_session(world.firm_a) as db:
        from sqlalchemy import func, select

        from app.modules.drafts.models import DraftLiveUpdate

        n = await db.scalar(select(func.count()).where(DraftLiveUpdate.draft_id == uuid.UUID(d["id"])))
    assert n == 0
    await live.reset()
