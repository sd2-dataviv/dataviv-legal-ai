"""Live co-editing of drafts (DRF-08, ADR-020): several people type into one draft at the same time.

Each open draft is a *room* holding a Yjs document (CRDT, via pycrdt) with one text, ``content``. Browsers
run Yjs and speak the standard y-websocket protocol over ``/v1/drafts/{id}/live``: sync (step 1, step 2,
update) and awareness (who is here, cursors). Concurrent keystrokes merge without conflicts or locks.

What stays exactly as in Step 2b (ADR-014): numbered immutable versions, approval of an exact version,
comments, audit. The live document is the *working copy*; "Save version" (or asking for approval) turns
it into the next version, crediting everyone who typed into it since the last one.

Rules the server enforces, whatever the browser does:
- The token travels in the WebSocket sub-protocol (``["dataviv", <token>]``), never in the URL.
- Matter access is checked on connect and every ``RECHECK_SECONDS``: removed or walled → disconnected.
- Viewers, and everyone while the draft waits for approval, are read-only: a change from them is not
  applied and the connection is closed (4403 viewer, 4423 locked) so the browser discards it.
- Every applied change is attributed to the authenticated user (``contributors``); names shown next to
  cursors come from the browser and are display only.

Text offsets: Python counts code points, pycrdt counts UTF-8 bytes, browsers count UTF-16 units. All
server-side edits go through ``Room.replace_span``, which converts, so Hindi and emoji stay intact.

Several API processes (gap C27). Each process has a ``Hub`` holding its rooms. With
``DATAVIV_LIVE_RELAY=postgres``, every change a process makes to a room (typing, cursors, server-side edits,
lock and status events) is written to ``draft_live_updates`` and announced with a small ``NOTIFY dataviv_live``
(firm, draft, row id, origin: well under PostgreSQL's 8,000-byte payload limit). The other processes LISTEN,
read the row and apply it to their own room, so browsers connected to different processes see one document.
Yjs updates are idempotent and commutative, so order and duplicates do not matter. A room that loads reads
the saved state plus any recent update rows, and saving the state merges with what is stored, so no process
overwrites another's edits. With the relay off (the default, one process), nothing changes from Step 2c.
A lock for approval reaches other processes within moments; a keystroke made on another process in that
instant lands in the working copy, never in the version sent for approval.
"""

import asyncio
import contextlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

from fastapi import WebSocket, WebSocketDisconnect
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import Forbidden, NotFound, Unauthorised, Unavailable
from app.core.permissions import EDIT_ROLES, matter_is_closed, matter_role
from app.core.platform import principal_from_bearer
from app.core.security import Principal
from app.db.session import after_commit, tenant_session
from app.modules.drafts.models import Draft, DraftLive, DraftLiveUpdate, DraftVersion

try:  # compiled (Rust) extension: optional, so the rest of the API runs where it is blocked (ADR-011)
    from pycrdt import (
        Awareness,
        Doc,
        Text,
        YSyncMessageType,
        create_awareness_message,
        create_sync_message,
        create_update_message,
        handle_sync_message,
        merge_updates,
        read_message,
        write_var_uint,
    )

    AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only where pycrdt cannot load
    AVAILABLE = False

log = logging.getLogger("dataviv.drafts.live")

TEXT = "content"
MSG_SYNC, MSG_AWARENESS, MSG_QUERY_AWARENESS = 0, 1, 3
MSG_APP = 100  # Dataviv events (JSON) on the same socket: changed, locked, access
CLOSE_TRY_LATER = 1013  # the standard "try again later" code
CLOSE_UNAUTHORISED, CLOSE_VIEWER, CLOSE_NOT_FOUND, CLOSE_LOCKED, CLOSE_UNAVAILABLE = (
    4401,
    4403,
    4404,
    4423,
    4503,
)
PERSIST_AFTER_SECONDS = 1.0
UNLOAD_AFTER_SECONDS = 60.0
RECHECK_SECONDS = 15.0

CHANNEL = "dataviv_live"
KEEP_UPDATES = timedelta(minutes=10)  # relayed changes kept this long (the saved state has them by then)
KEEP_SIGNALS = timedelta(minutes=2)  # cursors and events matter only for a moment
RELAY_BATCH_SECONDS = 0.02  # collect keystrokes this long into one transaction


class LiveSettings(BaseSettings):
    """``DATAVIV_LIVE_RELAY=postgres`` when more than one API process serves the same database."""

    model_config = SettingsConfigDict(
        env_prefix="DATAVIV_", env_file=Path(__file__).resolve().parents[3] / ".env", extra="ignore"
    )
    live_relay: Literal["none", "postgres"] = "none"


class Conn(Protocol):
    user_id: uuid.UUID
    can_edit: bool

    async def send(self, data: bytes) -> None: ...
    async def close(self, code: int, reason: str) -> None: ...


def app_message(payload: dict[str, Any]) -> bytes:
    body = json.dumps(payload, default=str).encode()
    return bytes(write_var_uint(MSG_APP)) + bytes(write_var_uint(len(body))) + body


def _cp_to_byte(s: str, i: int) -> int:
    return len(s[:i].encode("utf-8"))


@dataclass(eq=False)
class Room:
    firm_id: uuid.UUID
    matter_id: uuid.UUID
    draft_id: uuid.UUID
    doc: Any
    locked: bool
    contributors: set[uuid.UUID] = field(default_factory=set)
    conns: dict[Conn, set[int]] = field(default_factory=dict)  # connection -> its awareness client ids
    hub: "Hub | None" = None
    _persist_task: asyncio.Task[None] | None = None
    _unload_task: asyncio.Task[None] | None = None

    def __post_init__(self) -> None:
        self.text: Any = self.doc.get(TEXT, type=Text)
        self.awareness: Any = Awareness(self.doc)

    # ------------------------------------------------------------------ reading and server-side edits

    def value(self) -> str:
        return str(self.text)

    async def _broadcast(self, data: bytes, exclude: Conn | None = None) -> None:
        targets = [c for c in self.conns if c is not exclude]
        results = await asyncio.gather(*(c.send(data) for c in targets), return_exceptions=True)
        for c, r in zip(targets, results, strict=True):
            if isinstance(r, Exception):
                log.info("dropping a live connection that failed to receive: %s", r)
                self.conns.pop(c, None)

    def _relay(self, kind: str, payload: bytes, by: set[uuid.UUID] | None = None) -> None:
        if self.hub is not None:
            self.hub.publish(self.firm_id, self.draft_id, kind, payload, by or set())

    async def replace_span(self, start: int, length: int, new: str, by: set[uuid.UUID]) -> None:
        """Replace ``length`` characters at ``start`` (code points) and send the change to everyone."""
        s = self.value()
        b0, b1 = _cp_to_byte(s, start), _cp_to_byte(s, start + length)
        before = self.doc.get_state()
        with self.doc.transaction():
            if b1 > b0:
                del self.text[b0:b1]
            if new:
                self.text.insert(b0, new)
        update = self.doc.get_update(before)
        self.contributors |= by
        self.schedule_persist()
        self._relay("update", update, by)
        await self._broadcast(create_update_message(update))

    async def replace_all(self, new: str, by: set[uuid.UUID]) -> None:
        """Make the text equal ``new`` with the smallest edit (common prefix and suffix kept)."""
        old = self.value()
        if old == new:
            return
        p = 0
        limit = min(len(old), len(new))
        while p < limit and old[p] == new[p]:
            p += 1
        q = 0
        while q < limit - p and old[len(old) - 1 - q] == new[len(new) - 1 - q]:
            q += 1
        await self.replace_span(p, len(old) - p - q, new[p : len(new) - q], by)

    async def event(self, payload: dict[str, Any]) -> None:
        await self._broadcast(app_message(payload))

    async def set_locked(self, locked: bool, status: str) -> None:
        self.locked = locked
        await self.event({"type": "status", "status": status, "locked": locked})

    # ------------------------------------------------------------------ changes from other API processes

    async def apply_remote(self, kind: str, payload: bytes, contributors: list[uuid.UUID]) -> None:
        if kind == "update":
            before_text, before_state = self.value(), self.doc.get_state()
            self.doc.apply_update(payload)
            if self.value() != before_text:
                self.contributors |= set(contributors)
            if self.value() != before_text or self.doc.get_state() != before_state:
                self.schedule_persist()
                await self._broadcast(create_update_message(payload))
        elif kind == "awareness":
            self.awareness.apply_awareness_update(read_message(payload[1:]), "relay")
            await self._broadcast(payload)
        elif kind == "event":
            event = json.loads(payload)
            if event.get("type") == "_contributors_cleared":
                self.contributors.clear()
                return
            if event.get("type") == "status" and "locked" in event:
                self.locked = bool(event["locked"])
            await self.event(event)

    # ------------------------------------------------------------------ connections

    async def join(self, conn: Conn) -> None:
        if self._unload_task is not None:
            self._unload_task.cancel()
            self._unload_task = None
        self.conns[conn] = set()
        await conn.send(app_message({"type": "hello", "can_edit": conn.can_edit, "locked": self.locked}))
        await conn.send(create_sync_message(self.doc))  # ask the browser for anything it has that we lack
        others = [cid for cid in self.awareness.states if cid != self.doc.client_id]
        if others:
            await conn.send(create_awareness_message(self.awareness.encode_awareness_update(others)))

    async def leave(self, conn: Conn) -> None:
        ids = self.conns.pop(conn, set())
        if ids:
            self.awareness.remove_awareness_states(list(ids), conn)
            message = create_awareness_message(self.awareness.encode_awareness_update(list(ids)))
            self._relay("awareness", message)
            await self._broadcast(message)
        if not self.conns:
            self._unload_task = asyncio.create_task(self._unload_later())

    def _changes_text(self, update: bytes) -> bool:
        """Would applying ``update`` change anything? Checked on a scratch copy, never on the room."""
        scratch: Any = Doc()
        scratch.apply_update(self.doc.get_update())
        scratch_text = scratch.get(TEXT, type=Text)
        before_text, before_state = str(scratch_text), scratch.get_state()
        scratch.apply_update(update)
        return str(scratch_text) != before_text or scratch.get_state() != before_state

    async def handle(self, conn: Conn, msg: bytes) -> None:
        if not msg:
            return
        kind = msg[0]
        if kind == MSG_SYNC and len(msg) > 1:
            sub = msg[1]
            if sub == YSyncMessageType.SYNC_STEP1:
                reply = handle_sync_message(msg[1:], self.doc)
                if reply:
                    await conn.send(reply)
                return
            if sub not in (YSyncMessageType.SYNC_STEP2, YSyncMessageType.SYNC_UPDATE):
                return
            update = read_message(msg[2:])
            if not conn.can_edit or self.locked:
                if self._changes_text(update):
                    code = CLOSE_VIEWER if not conn.can_edit else CLOSE_LOCKED
                    reason = "Read only: viewers cannot edit" if not conn.can_edit else "Waiting for approval"
                    self.conns.pop(conn, None)
                    await conn.close(code, reason)
                return
            before, before_state = self.value(), self.doc.get_state()
            handle_sync_message(msg[1:], self.doc)
            text_changed = self.value() != before
            if text_changed:
                self.contributors.add(conn.user_id)
            if text_changed or self.doc.get_state() != before_state:
                self.schedule_persist()
                self._relay("update", update, {conn.user_id} if text_changed else set())
                await self._broadcast(create_update_message(update), exclude=conn)
        elif kind == MSG_AWARENESS:
            payload = read_message(msg[1:])
            known = set(self.awareness.states)
            self.awareness.apply_awareness_update(payload, conn)
            if conn in self.conns:
                self.conns[conn] |= set(self.awareness.states) - known
            self._relay("awareness", msg)
            await self._broadcast(msg, exclude=conn)
        elif kind == MSG_QUERY_AWARENESS:
            ids = [cid for cid in self.awareness.states if cid != self.doc.client_id]
            if ids:
                await conn.send(create_awareness_message(self.awareness.encode_awareness_update(ids)))

    # ------------------------------------------------------------------ persistence

    def schedule_persist(self) -> None:
        if self._persist_task is None or self._persist_task.done():
            self._persist_task = asyncio.create_task(self._persist_later())

    async def _persist_later(self) -> None:
        await asyncio.sleep(PERSIST_AFTER_SECONDS)
        await self.persist()

    async def _save(self, db: AsyncSession) -> None:
        state = self.doc.get_update()
        relayed = self.hub is not None and self.hub.relay
        if relayed:  # another process may have saved changes this one has not seen yet: keep both
            stored = await db.scalar(
                select(DraftLive.state).where(DraftLive.draft_id == self.draft_id).with_for_update()
            )
            if stored:
                state = merge_updates(stored, state)
        stmt = pg_insert(DraftLive).values(
            draft_id=self.draft_id,
            firm_id=self.firm_id,
            matter_id=self.matter_id,
            state=state,
            contributors=sorted(self.contributors),
        )
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=[DraftLive.draft_id],
                set_={
                    "state": stmt.excluded.state,
                    "contributors": stmt.excluded.contributors,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
        )
        if relayed:
            await db.execute(
                delete(DraftLiveUpdate).where(
                    DraftLiveUpdate.draft_id == self.draft_id,
                    (
                        (DraftLiveUpdate.created_at < func.now() - KEEP_UPDATES)
                        | (
                            (DraftLiveUpdate.kind != "update")
                            & (DraftLiveUpdate.created_at < func.now() - KEEP_SIGNALS)
                        )
                    ),
                )
            )

    async def persist(self, db: AsyncSession | None = None) -> None:
        try:
            if db is not None:
                await self._save(db)
            else:
                async with tenant_session(self.firm_id) as s:
                    await self._save(s)
        except Exception:
            log.exception("could not save the live copy of draft %s", self.draft_id)

    async def _unload_later(self) -> None:
        await asyncio.sleep(UNLOAD_AFTER_SECONDS)
        if not self.conns:
            await self.persist()
            if self.hub is not None and self.hub.rooms.get(self.draft_id) is self:
                self.hub.rooms.pop(self.draft_id, None)


# ---------------------------------------------------------------------- registry and relay


class Hub:
    """The rooms of one API process, and (optionally) the relay that keeps them in step with other processes."""

    def __init__(self, relay: bool | None = None) -> None:
        self.origin = uuid.uuid4()
        self.rooms: dict[uuid.UUID, Room] = {}
        self.loading: dict[uuid.UUID, asyncio.Lock] = {}
        self._relay_setting = relay  # None: from DATAVIV_LIVE_RELAY
        self._listener: Any = None
        self._listen_lock: asyncio.Lock | None = None
        self._outbox: list[tuple[uuid.UUID, uuid.UUID, str, bytes, list[uuid.UUID]]] = []
        self._sender: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[Any]] = set()

    @property
    def relay(self) -> bool:
        if self._relay_setting is None:  # read once per process
            self._relay_setting = LiveSettings().live_relay == "postgres"
        return self._relay_setting

    # ------------------------------------------------------------------ rooms

    async def room_for(self, db: AsyncSession, draft: Draft) -> Room | None:
        """The live room of a draft, loaded (or created from the current version) on first use.

        Uses the caller's session, so it is safe inside a transaction that holds the draft's row lock.
        Returns None where live editing is unavailable (pycrdt cannot load).
        """
        if not AVAILABLE:
            return None
        room = self.rooms.get(draft.id)
        if room is not None:
            return room
        if self.relay:
            await self.listen()
        lock = self.loading.setdefault(draft.id, asyncio.Lock())
        async with lock:
            room = self.rooms.get(draft.id)
            if room is not None:
                return room
            saved = await db.get(DraftLive, draft.id)
            doc: Any = Doc()
            if saved is not None:
                doc.apply_update(saved.state)
                contributors = set(saved.contributors or [])
            else:
                content = await db.scalar(
                    select(DraftVersion.content).where(
                        DraftVersion.draft_id == draft.id, DraftVersion.version_no == draft.current_version_no
                    )
                )
                doc.get(TEXT, type=Text).insert(0, content or "")
                contributors = set()
            if self.relay:  # changes other processes made that may not be in the saved state yet
                for update, by in (
                    await db.execute(
                        select(DraftLiveUpdate.payload, DraftLiveUpdate.contributors)
                        .where(DraftLiveUpdate.draft_id == draft.id, DraftLiveUpdate.kind == "update")
                        .order_by(DraftLiveUpdate.id)
                    )
                ).all():
                    doc.apply_update(update)
                    contributors |= set(by or [])
            room = Room(
                draft.firm_id,
                draft.matter_id,
                draft.id,
                doc,
                draft.status == "in_review",
                contributors,
                hub=self,
            )
            if saved is None:
                await room.persist(db)  # the base every browser builds on must exist before anyone edits
            self.rooms[draft.id] = room
            return room

    def loaded(self, draft_id: uuid.UUID) -> Room | None:
        return self.rooms.get(draft_id)

    def notify(
        self, db: AsyncSession, draft_id: uuid.UUID, payload: dict[str, Any], firm_id: uuid.UUID | None = None
    ) -> None:
        async def send() -> None:
            room = self.rooms.get(draft_id)
            if room is not None:
                await room.event(payload)
            if firm_id is not None:
                self.publish(firm_id, draft_id, "event", json.dumps(payload, default=str).encode())

        after_commit(db, send)

    async def set_locked(self, firm_id: uuid.UUID, draft_id: uuid.UUID, locked: bool, status: str) -> None:
        room = self.rooms.get(draft_id)
        if room is not None:
            await room.set_locked(locked, status)
        self.publish(
            firm_id,
            draft_id,
            "event",
            json.dumps({"type": "status", "status": status, "locked": locked}).encode(),
        )

    def contributors_cleared(self, db: AsyncSession, draft: Draft) -> None:
        """A version was saved from the working copy: other processes forget who typed since the last one."""

        async def send() -> None:
            self.publish(draft.firm_id, draft.id, "event", b'{"type": "_contributors_cleared"}')

        after_commit(db, send)

    # ------------------------------------------------------------------ the relay: out

    def publish(
        self,
        firm_id: uuid.UUID,
        draft_id: uuid.UUID,
        kind: str,
        payload: bytes,
        by: set[uuid.UUID] | list[uuid.UUID] | None = None,
    ) -> None:
        if not self.relay:
            return
        self._outbox.append((firm_id, draft_id, kind, payload, sorted(by or [])))
        if self._sender is None or self._sender.done():
            self._sender = asyncio.create_task(self._send())

    async def _send(self) -> None:
        await asyncio.sleep(RELAY_BATCH_SECONDS)
        while self._outbox:
            batch, self._outbox = self._outbox, []
            by_firm: dict[uuid.UUID, list[tuple[uuid.UUID, uuid.UUID, str, bytes, list[uuid.UUID]]]] = {}
            for item in batch:
                by_firm.setdefault(item[0], []).append(item)
            for firm_id, items in by_firm.items():
                try:
                    async with tenant_session(firm_id) as db:
                        for _, draft_id, kind, payload, by in items:
                            row_id = await db.scalar(
                                pg_insert(DraftLiveUpdate)
                                .values(
                                    firm_id=firm_id,
                                    draft_id=draft_id,
                                    origin=self.origin,
                                    kind=kind,
                                    payload=payload,
                                    contributors=by,
                                )
                                .returning(DraftLiveUpdate.id)
                            )
                            # delivered to the listeners when this transaction commits
                            await db.execute(
                                select(
                                    func.pg_notify(CHANNEL, f"{firm_id}:{draft_id}:{row_id}:{self.origin}")
                                )
                            )
                except Exception:
                    log.exception("could not pass live changes of firm %s to other processes", firm_id)

    # ------------------------------------------------------------------ the relay: in

    async def listen(self) -> None:
        """Start listening for other processes' changes (once; again after the connection drops)."""
        if self._listener is not None:
            return
        if self._listen_lock is None:
            self._listen_lock = asyncio.Lock()
        async with self._listen_lock:
            if self._listener is not None:
                return
            import asyncpg  # the database driver; one plain connection per process does the listening

            dsn = get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
            try:
                conn = await asyncpg.connect(dsn)
                await conn.add_listener(CHANNEL, self._heard)
                conn.add_termination_listener(self._lost)
            except Exception:
                log.exception("live relay: cannot listen for other processes; edits stay in this process")
                return
            self._listener = conn
        await self._catch_up()

    def _lost(self, _conn: Any) -> None:
        log.warning("live relay: the listening connection closed; it reconnects on the next live change")
        self._listener = None

    def _heard(self, _conn: Any, _pid: int, _channel: str, payload: str) -> None:
        try:
            firm, draft, row, origin = payload.split(":")
            firm_id, draft_id, row_id, origin_id = (
                uuid.UUID(firm),
                uuid.UUID(draft),
                int(row),
                uuid.UUID(origin),
            )
        except ValueError:
            return
        if origin_id == self.origin or draft_id not in self.rooms:
            return
        task = asyncio.create_task(self._fetch(firm_id, draft_id, row_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _fetch(self, firm_id: uuid.UUID, draft_id: uuid.UUID, row_id: int) -> None:
        try:
            async with tenant_session(firm_id) as db:
                row = await db.get(DraftLiveUpdate, row_id)
            room = self.rooms.get(draft_id)
            if row is not None and room is not None:
                await room.apply_remote(row.kind, row.payload, list(row.contributors or []))
        except Exception:
            log.exception("live relay: could not apply change %s of draft %s", row_id, draft_id)

    async def _catch_up(self) -> None:
        """After (re)connecting: apply whatever other processes wrote for the rooms held here."""
        for room in list(self.rooms.values()):
            try:
                async with tenant_session(room.firm_id) as db:
                    rows = (
                        await db.execute(
                            select(DraftLiveUpdate.payload, DraftLiveUpdate.contributors).where(
                                DraftLiveUpdate.draft_id == room.draft_id,
                                DraftLiveUpdate.kind == "update",
                                DraftLiveUpdate.origin != self.origin,
                            )
                        )
                    ).all()
                for update, by in rows:
                    await room.apply_remote("update", update, list(by or []))
            except Exception:
                log.exception("live relay: could not catch up draft %s", room.draft_id)

    # ------------------------------------------------------------------ tests and shutdown

    async def settle(self) -> None:
        """Tests: wait until queued relay messages are written and heard changes applied."""
        for _ in range(100):
            pending = [t for t in [self._sender, *self._tasks] if t is not None and not t.done()]
            if not pending and not self._outbox:
                return
            await asyncio.gather(*pending, return_exceptions=True)
            await asyncio.sleep(0)

    async def flush_all(self) -> None:
        tasks = [
            r._persist_task for r in self.rooms.values() if r._persist_task and not r._persist_task.done()
        ]
        for t in tasks:
            with contextlib.suppress(Exception):
                await t

    async def reset(self) -> None:
        await self.flush_all()
        await self.settle()
        for r in self.rooms.values():
            for t in (r._persist_task, r._unload_task):
                if t is not None and not t.done():
                    t.cancel()
        self.rooms.clear()
        self.loading.clear()

    async def close(self) -> None:
        """Stop listening (tests, shutdown)."""
        await self.settle()
        conn, self._listener = self._listener, None
        if conn is not None:
            with contextlib.suppress(Exception):
                await conn.close()


hub = Hub()  # this process's rooms


async def room_for(db: AsyncSession, draft: Draft) -> Room | None:
    return await hub.room_for(db, draft)


def loaded(draft_id: uuid.UUID) -> Room | None:
    return hub.loaded(draft_id)


def notify(
    db: AsyncSession, draft_id: uuid.UUID, payload: dict[str, Any], *, firm_id: uuid.UUID | None = None
) -> None:
    """Tell everyone in the draft's room (in every API process) once this transaction commits."""
    hub.notify(db, draft_id, payload, firm_id)


async def set_locked(firm_id: uuid.UUID, draft_id: uuid.UUID, locked: bool, status: str) -> None:
    await hub.set_locked(firm_id, draft_id, locked, status)


def contributors_cleared(db: AsyncSession, draft: Draft) -> None:
    hub.contributors_cleared(db, draft)


async def flush_all() -> None:
    """Tests: wait for pending saves of every room."""
    await hub.flush_all()


async def reset() -> None:
    """Tests: forget every room (they are reloaded from the database on next use)."""
    await hub.reset()


# ---------------------------------------------------------------------- the socket


@dataclass(eq=False)
class WsConn:
    ws: WebSocket
    user_id: uuid.UUID
    can_edit: bool

    async def send(self, data: bytes) -> None:
        await self.ws.send_bytes(data)

    async def close(self, code: int, reason: str) -> None:
        with contextlib.suppress(Exception):
            await self.ws.close(code=code, reason=reason)


async def _close(ws: WebSocket, code: int, reason: str) -> None:
    with contextlib.suppress(Exception):
        await ws.close(code=code, reason=reason)


async def _recheck(conn: WsConn, p: Principal, room: Room) -> None:
    """Re-check matter access while connected: removed or walled people are disconnected."""
    while True:
        await asyncio.sleep(RECHECK_SECONDS)
        async with tenant_session(p.firm_id) as db:
            role = await matter_role(db, p, room.matter_id)
            closed = await matter_is_closed(db, room.matter_id)
        if role is None:
            room.conns.pop(conn, None)
            await conn.close(CLOSE_NOT_FOUND, "You no longer have access to this matter")
            return
        can_edit = role in EDIT_ROLES and not closed
        if can_edit != conn.can_edit:
            conn.can_edit = can_edit
            await conn.send(app_message({"type": "access", "can_edit": can_edit}))


async def serve(ws: WebSocket, draft_id: uuid.UUID) -> None:
    """One browser in one draft: authenticate, check access, then relay Yjs messages until it leaves."""
    from app.modules.drafts.service import draft_for_live

    offered = [x.strip() for x in ws.headers.get("sec-websocket-protocol", "").split(",") if x.strip()]
    ours = bool(offered) and offered[0] == "dataviv"
    await ws.accept(subprotocol="dataviv" if ours else None)  # accept first, so close codes reach the browser
    if not AVAILABLE:
        return await _close(ws, CLOSE_UNAVAILABLE, "Live editing is not available on this server")
    if not ours or len(offered) < 2:
        return await _close(ws, CLOSE_UNAUTHORISED, "Missing token")
    try:
        p = await principal_from_bearer(offered[1])
    except (Unauthorised, Forbidden):
        return await _close(ws, CLOSE_UNAUTHORISED, "Invalid or expired token")
    except Unavailable:
        return await _close(ws, CLOSE_TRY_LATER, "Sign-in cannot be checked right now")  # the editor retries
    try:
        async with tenant_session(p.firm_id) as db:
            draft, role = await draft_for_live(db, p, draft_id)
            room = await room_for(db, draft)
            closed = await matter_is_closed(db, draft.matter_id)  # a closed matter is read only (gap C22)
    except NotFound:
        return await _close(ws, CLOSE_NOT_FOUND, "Draft not found")
    assert room is not None
    conn = WsConn(ws, p.user_id, role in EDIT_ROLES and not closed)
    await room.join(conn)
    recheck = asyncio.create_task(_recheck(conn, p, room))
    try:
        while conn in room.conns:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            data = message.get("bytes")
            if data:
                await room.handle(conn, data)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        recheck.cancel()
        await room.leave(conn)
