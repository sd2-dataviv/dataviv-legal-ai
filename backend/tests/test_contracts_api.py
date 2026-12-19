"""CTR-01..CTR-08: the contract register and deadlines end to end, with the offline model."""

import io
import uuid
import zipfile
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from typing import Any

import pytest
from httpx import AsyncClient

from app.core import llm
from app.core.config import get_settings
from app.db.session import tenant_session
from app.modules.contracts.dates import today
from app.modules.contracts.extract import SCHEMA_TITLE
from app.modules.vault.models import Document
from tests.conftest import World
from tests.test_drafts_api import team
from tests.test_vault_api import upload

RunJobs = Callable[[], Awaitable[int]]


def say(d: date) -> str:
    return f"{d.day} {d:%B %Y}"


def ahead(days: int) -> date:
    return today() + timedelta(days=days)


START, END, PAY, HEARING = ahead(-300), ahead(80), ahead(5), ahead(25)


def agreement(end: date = END) -> bytes:
    return (
        "SERVICE AGREEMENT\n\nThis Agreement is entered into between Acme Limited and Zenith Private Limited, the "
        f"parties.\n\n1. TERM\n1.1 The agreement shall commence and take effect on {say(START)}.\n"
        f"1.2 The agreement shall expire and end on {say(end)}.\n\n"
        "2. RENEWAL\n2.1 At the end of the term renewal is automatic unless stopped.\n\n"
        "3. NOTICE\n3.1 A party must give sixty days notice to stop renewal or to terminate.\n\n"
        f"4. FEES\n4.1 The Client shall pay the second instalment of Rs. 5,00,000 by {say(PAY)}.\n"
    ).encode()


ORDER = (
    "IN THE HIGH COURT OF DELHI\n\nORDER dated 3 March 2020\n\nPresent: Mr Rao for the petitioner.\n\n"
    f"List the matter for hearing on {say(HEARING)}.\n"
).encode()


async def scanned(
    client: AsyncClient, world: World, matter: dict[str, Any], run_jobs: RunJobs
) -> tuple[str, dict[str, str]]:
    """A matter with an agreement and an order, both read for dates by the associate."""
    mid = await team(client, world, matter)
    h = world.associate_a.headers
    res = await upload(client, mid, h, ("service agreement.txt", agreement()), ("order.txt", ORDER))
    await run_jobs()
    r = await client.post(f"/v1/matters/{mid}/deadline-scan", json={}, headers=h)
    assert r.status_code == 202 and r.json()["job"]["total"] == 2, r.text
    await run_jobs()
    return mid, {f["filename"]: f["document_id"] for f in res["files"]}


async def deadlines(client: AsyncClient, h: dict[str, str], **params: Any) -> list[dict[str, Any]]:
    r = await client.get("/v1/deadlines", params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


async def the_contract(client: AsyncClient, h: dict[str, str], mid: str) -> dict[str, Any]:
    [c] = (await client.get("/v1/contracts", params={"matter_id": mid}, headers=h)).json()
    return (await client.get(f"/v1/contracts/{c['id']}", headers=h)).json()  # type: ignore[no-any-return]


async def test_documents_become_a_register_and_a_diary(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    mid, docs = await scanned(client, world, new_matter, run_jobs)
    h = world.associate_a.headers
    c = await the_contract(client, h, mid)  # only the agreement, not the order
    assert c["document_id"] == docs["service agreement.txt"] and c["title"] == "service agreement"
    assert c["effective_date"] == str(START) and c["expiry_date"] == str(END) and c["state"] == "expiring"
    assert c["renewal"] == "auto" and (c["notice_count"], c["notice_unit"]) == (60, "days")
    assert c["notice_deadline"] == str(END - timedelta(days=60)) and c["confirmed_by"] is None
    proof = c["evidence"]["expiry_date"]
    assert proof["verified"] is True and say(END) in proof["quote"] and proof["chunk_id"]

    rows = await deadlines(client, h, matter_id=mid)
    assert [(d["kind"], d["due_date"], d["source"]) for d in rows] == [
        ("payment", str(PAY), "document"),
        *sorted(
            [
                ("renewal_notice", str(END - timedelta(days=60)), "contract"),
                ("hearing", str(HEARING), "document"),
            ],
            key=lambda x: x[1],
        ),
        ("expiry", str(END), "contract"),
    ]
    assert all(d["confirmed_by"] is None and d["verified"] and d["chunk_id"] for d in rows)
    assert rows[0]["urgency"] == "soon" and rows[0]["days_left"] == 5

    s = (await client.get("/v1/deadlines/summary", params={"matter_id": mid}, headers=h)).json()
    assert (s["overdue"], s["next_7"], s["next_30"], s["to_check"]) == (0, 1, 3, 4)
    assert (s["contracts"], s["contracts_expiring"]) == (1, 1)
    scan = (await client.get(f"/v1/matters/{mid}/deadline-scan", headers=h)).json()
    assert (scan["unread"], scan["read"], scan["job"]["status"], scan["problems"]) == (0, 2, "succeeded", [])
    again = await client.post(f"/v1/matters/{mid}/deadline-scan", json={}, headers=h)
    assert again.status_code == 422  # nothing new to read


async def test_confirming_and_renewing_a_contract_moves_its_deadlines(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    mid, _ = await scanned(client, world, new_matter, run_jobs)
    h = world.associate_a.headers
    c = await the_contract(client, h, mid)
    url = f"/v1/contracts/{c['id']}"
    c = (await client.post(f"{url}/confirm", headers=h)).json()
    assert c["confirmed_by"]["id"] == str(world.associate_a.id)
    own = {d["kind"]: d for d in c["deadlines"] if d["source"] == "contract"}
    assert all(d["confirmed_by"] for d in own.values())

    # its own dates are changed on the contract, never on the deadline; done is fine
    expiry = f"/v1/deadlines/{own['expiry']['id']}"
    assert (await client.patch(expiry, json={"due_date": str(ahead(9))}, headers=h)).status_code == 409
    r = await client.patch(expiry, json={"status": "done"}, headers=h)
    assert r.json()["status"] == "done" and r.json()["closed_by"]["id"] == str(world.associate_a.id)

    new_end = ahead(445)
    c = (await client.patch(url, json={"expiry_date": str(new_end)}, headers=h)).json()
    own = {d["kind"]: d for d in c["deadlines"] if d["source"] == "contract"}
    assert c["state"] == "active" and own["expiry"]["status"] == "open"  # a renewed term is a new deadline
    assert own["expiry"]["due_date"] == str(new_end) and own["expiry"]["quote"] is None
    assert own["renewal_notice"]["due_date"] == str(new_end - timedelta(days=60))

    def own_statuses(c: dict[str, Any]) -> list[str]:
        return sorted(d["status"] for d in c["deadlines"] if d["source"] == "contract")

    # the old term's deadline someone marked done stays, with who did it (gap B1)
    assert own_statuses(c) == ["done", "open", "open"]
    c = (await client.patch(url, json={"terminated_on": str(today())}, headers=h)).json()
    assert c["state"] == "terminated" and c["notice_deadline"] is None
    assert own_statuses(c) == ["dismissed", "dismissed", "done"]
    c = (await client.patch(url, json={"terminated_on": None}, headers=h)).json()  # entered by mistake
    assert own_statuses(c) == ["done", "open", "open"]

    assert (await client.patch(url, json={"expiry_date": "2001-01-01"}, headers=h)).status_code == 422
    assert (await client.patch(url, json={"notice_unit": None}, headers=h)).status_code == 422
    assert (await client.delete(url, headers=h)).status_code == 204
    assert (await client.get(url, headers=h)).status_code == 404
    left = await deadlines(client, h, matter_id=mid)
    assert {d["source"] for d in left} == {"document"} and all(d["contract_id"] is None for d in left)


async def test_a_new_version_is_read_again_without_losing_peoples_work(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    mid, _ = await scanned(client, world, new_matter, run_jobs)
    h = world.associate_a.headers
    c = await the_contract(client, h, mid)
    await client.post(f"/v1/contracts/{c['id']}/confirm", headers=h)
    payment = next(d for d in await deadlines(client, h, matter_id=mid) if d["kind"] == "payment")
    await client.patch(f"/v1/deadlines/{payment['id']}", json={"status": "dismissed"}, headers=h)

    later = ahead(120)
    await upload(client, mid, h, ("service agreement.txt", agreement(later)))
    await run_jobs()
    # the old passages are gone: the contract must still open and save, without dead links
    c = await the_contract(client, h, mid)
    assert c["evidence"]["expiry_date"]["chunk_id"] is None
    r = await client.patch(f"/v1/contracts/{c['id']}", json={"notes": "Amended copy received"}, headers=h)
    assert r.status_code == 200, r.text

    scan = (await client.post(f"/v1/matters/{mid}/deadline-scan", json={}, headers=h)).json()
    assert scan["job"]["total"] == 1  # only the new version
    await run_jobs()
    c = await the_contract(client, h, mid)
    assert c["expiry_date"] == str(END) and c["confirmed_by"]  # what a person confirmed stands...
    assert f"{later:%d %B %Y}" in c["evidence"]["expiry_date"]["conflict"]  # ...and the change is pointed out
    rows = await deadlines(client, h, matter_id=mid, status="all")
    assert [d["status"] for d in rows if d["kind"] == "payment"] == ["dismissed"]  # not proposed twice


async def test_deadlines_by_hand_assigned_filtered_and_closed(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    mid = await team(client, world, new_matter)
    h, url = world.associate_a.headers, f"/v1/matters/{mid}/deadlines"

    async def add(title: str, days: int, **kw: Any) -> dict[str, Any]:
        r = await client.post(url, json={"title": title, "due_date": str(ahead(days)), **kw}, headers=h)
        assert r.status_code == 201, r.text
        return r.json()  # type: ignore[no-any-return]

    late = await add("File rejoinder", -2, kind="filing")
    limitation = await add(
        "Limitation for appeal", 25, kind="limitation", assigned_to=str(world.partner_a.id)
    )
    await add("Annual review", 200)
    assert late["urgency"] == "overdue" and late["confirmed_by"]["id"] == str(world.associate_a.id)
    assert limitation["remind_days"] == 30 and limitation["urgency"] == "soon"

    async def titles(headers: dict[str, str] = h, **params: Any) -> list[str]:
        return [d["title"] for d in await deadlines(client, headers, matter_id=mid, **params)]

    assert await titles() == ["File rejoinder", "Limitation for appeal", "Annual review"]
    assert await titles(within_days=7) == ["File rejoinder"]  # overdue still counts
    assert await titles(overdue=True) == ["File rejoinder"]
    assert await titles(world.partner_a.headers, mine=True) == ["Limitation for appeal"]
    assert await titles(to_check=True) == []

    one = f"/v1/deadlines/{late['id']}"
    assert (await client.patch(one, json={"status": "done"}, headers=h)).json()["urgency"] == "closed"
    assert await titles(status="done") == ["File rejoinder"]
    r = await client.patch(one, json={"status": "open", "assigned_to": str(world.associate_a.id)}, headers=h)
    assert r.json()["closed_by"] is None and r.json()["assigned_to"]["id"] == str(world.associate_a.id)
    assert (await client.patch(one, json={"assigned_to": None}, headers=h)).json()["assigned_to"] is None
    assert (await client.patch(one, json={"title": " "}, headers=h)).status_code == 422
    assert (await client.patch(one, json={"due_date": None}, headers=h)).status_code == 422
    r = await client.patch(one, json={"assigned_to": str(world.admin_a.id)}, headers=h)
    assert r.status_code == 422  # not on the matter


async def test_contracts_and_deadlines_follow_matter_permissions(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    mid, docs = await scanned(client, world, new_matter, run_jobs)
    viewer = world.paralegal_a.headers
    c = await the_contract(client, viewer, mid)
    d = c["deadlines"][0]
    assert c["can_edit"] is False and d["can_edit"] is False
    new = {"title": "X", "due_date": str(ahead(1))}
    for method, path, body in (
        ("PATCH", f"/v1/contracts/{c['id']}", {"notes": "x"}),
        ("POST", f"/v1/contracts/{c['id']}/confirm", None),
        ("DELETE", f"/v1/contracts/{c['id']}", None),
        ("POST", f"/v1/matters/{mid}/contracts", {"title": "X"}),
        ("PATCH", f"/v1/deadlines/{d['id']}", {"status": "done"}),
        ("POST", f"/v1/matters/{mid}/deadlines", new),
        ("POST", f"/v1/matters/{mid}/deadline-scan", {}),
    ):
        assert (await client.request(method, path, json=body, headers=viewer)).status_code == 403, path
        r = await client.request(method, path, json=body, headers=world.partner_b.headers)
        assert r.status_code == 404, path
        # A firm admin reads every matter's register (Step 10) but changes nothing on a matter they are not on
        r = await client.request(method, path, json=body, headers=world.admin_a.headers)
        assert r.status_code == 403, path

    h = world.partner_b.headers  # another firm: nothing
    assert mid not in {x["matter_id"] for x in await deadlines(client, h, status="all")}
    assert mid not in {x["matter_id"] for x in (await client.get("/v1/contracts", headers=h)).json()}
    assert (await client.get("/v1/deadlines", params={"matter_id": mid}, headers=h)).status_code == 404
    admin = world.admin_a.headers
    assert mid in {x["matter_id"] for x in await deadlines(client, admin, status="all")}
    assert mid in {x["matter_id"] for x in (await client.get("/v1/contracts", headers=admin)).json()}
    for outsider in (world.admin_a, world.partner_b):  # the matter itself stays closed to both
        h = outsider.headers
        assert (await client.get(f"/v1/matters/{mid}/deadline-scan", headers=h)).status_code == 404
        assert (await client.get(f"/v1/matters/{mid}", headers=h)).status_code == 404

    assert mid in {x["matter_id"] for x in await deadlines(client, world.associate_a.headers)}
    r = await client.post(
        f"/v1/matters/{mid}/walls",
        json={"user_id": str(world.associate_a.id), "reason": "Conflict"},
        headers=world.admin_a.headers,
    )
    assert r.status_code == 201, r.text
    h = world.associate_a.headers  # still a member, now walled: gone at once from every list and export
    assert mid not in {x["matter_id"] for x in await deadlines(client, h, status="all")}
    assert (await client.get(f"/v1/contracts/{c['id']}", headers=h)).status_code == 404
    ics = await client.get("/v1/deadlines/calendar.ics", headers=h)
    assert d["id"] not in ics.text

    other = await client.post(
        "/v1/matters", json={"title": "Other matter", "client_name": "Y"}, headers=world.partner_a.headers
    )
    oid = other.json()["id"]
    for path, body in (
        ("contracts", {"title": "X", "document_id": docs["order.txt"]}),
        ("deadlines", {**new, "contract_id": c["id"]}),
        ("deadlines", {**new, "document_id": docs["order.txt"]}),
        ("deadline-scan", {"document_ids": [docs["order.txt"]]}),
    ):
        r = await client.post(f"/v1/matters/{oid}/{path}", json=body, headers=world.partner_a.headers)
        assert r.status_code == 404, path  # nothing crosses from one matter to another


async def test_contract_by_hand_and_exports(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    mid, docs = await scanned(client, world, new_matter, run_jobs)
    h = world.associate_a.headers
    url = f"/v1/matters/{mid}/contracts"
    r = await client.post(url, json={"title": "X", "document_id": docs["service agreement.txt"]}, headers=h)
    assert r.status_code == 409  # already on the register
    r = await client.post(
        url,
        json={
            "title": "Office lease; Saket, Delhi",
            "expiry_date": str(ahead(40)),
            "renewal": "none",
            "notice_count": 1,
            "notice_unit": "months",
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    lease = r.json()
    assert lease["confirmed_by"] and [d["kind"] for d in lease["deadlines"]] == [
        "expiry"
    ]  # no renewal, no notice
    old = await client.post(url, json={"title": "Old NDA", "expiry_date": str(ahead(-400))}, headers=h)
    assert old.json()["state"] == "expired" and old.json()["deadlines"] == []  # no stale reminders

    async def names(**params: Any) -> list[str]:
        r = await client.get("/v1/contracts", params={"matter_id": mid, **params}, headers=h)
        return [c["title"] for c in r.json()]

    assert await names() == ["Old NDA", "Office lease; Saket, Delhi", "service agreement"]
    assert await names(state="expired") == ["Old NDA"] and await names(q="saket") == [lease["title"]]
    assert await names(q="100%") == []  # wildcards are plain text

    ics = await client.get("/v1/deadlines/calendar.ics", params={"matter_id": mid}, headers=h)
    text = ics.text.replace("\r\n ", "")
    assert ics.headers["content-type"].startswith("text/calendar") and text.count("BEGIN:VEVENT") == 5
    assert "SUMMARY:Office lease\\; Saket\\, Delhi ends" in text and "TRIGGER:-P60D" in text
    assert "SUMMARY:[To check] " in text and f"DTSTART;VALUE=DATE:{PAY:%Y%m%d}" in text
    x = await client.get("/v1/contracts/export", params={"matter_id": mid}, headers=world.paralegal_a.headers)
    with zipfile.ZipFile(io.BytesIO(x.content)) as z:
        register = z.read("xl/worksheets/sheet1.xml").decode()
        assert "Old NDA" in register and "NOT CHECKED" in register
        assert "second instalment" in z.read("xl/worksheets/sheet2.xml").decode()


async def test_dates_the_model_misses_and_scanned_pages_are_not_lost(
    client: AsyncClient,
    world: World,
    new_matter: dict[str, Any],
    run_jobs: RunJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mid = await team(client, world, new_matter)
    h = world.associate_a.headers
    res = await upload(client, mid, h, ("order.txt", ORDER), ("service agreement.txt", agreement()))
    await run_jobs()
    url = f"/v1/matters/{mid}/deadline-scan"
    with monkeypatch.context() as m:
        m.setitem(llm._FAKE_STRUCTURED, SCHEMA_TITLE, lambda _: {"deadlines": []})
        await client.post(url, json={}, headers=h)
        await run_jobs()
    rows = {d["due_date"]: d for d in await deadlines(client, h, matter_id=mid) if d["source"] == "document"}
    assert set(rows) == {str(PAY), str(HEARING)}  # the contract's own end is not repeated
    assert all("passed over" in d["flag"] for d in rows.values()) and rows[str(HEARING)]["kind"] == "hearing"

    # Read again: the model names the payment, and the same row takes the better description
    doc = next(f["document_id"] for f in res["files"] if f["filename"] == "service agreement.txt")
    async with tenant_session(world.associate_a.firm_id) as db:
        (await db.get_one(Document, uuid.UUID(doc))).ocr_pending_pages = [2, 3]
    await client.post(url, json={"document_ids": [doc]}, headers=h)
    await run_jobs()
    [pay] = [d for d in await deadlines(client, h, matter_id=mid) if d["due_date"] == str(PAY)]
    assert pay["id"] == rows[str(PAY)]["id"] and pay["kind"] == "payment" and pay["flag"] is None
    [problem] = (await client.get(url, headers=h)).json()["problems"]
    assert problem["document_id"] == doc and problem["note"].startswith("Pages 2, 3 are scans")


async def test_failures_and_long_documents_are_reported_not_hidden(
    client: AsyncClient,
    world: World,
    new_matter: dict[str, Any],
    run_jobs: RunJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mid = await team(client, world, new_matter)
    h = world.associate_a.headers
    await upload(client, mid, h, ("order.txt", ORDER))
    await run_jobs()
    url = f"/v1/matters/{mid}/deadline-scan"
    with monkeypatch.context() as m:
        m.setitem(llm._FAKE_STRUCTURED, SCHEMA_TITLE, lambda _: {"wrong": "shape"})
        await client.post(url, json={}, headers=h)
        busy = await client.post(url, json={}, headers=h)
        assert busy.status_code == 409
        await run_jobs()
    scan = (await client.get(url, headers=h)).json()
    assert scan["job"]["status"] == "failed" and scan["unread"] == 1  # still to be read
    assert scan["problems"][0]["status"] == "failed" and "could not be read" in scan["problems"][0]["note"]

    with monkeypatch.context() as m:
        m.setattr(get_settings(), "deadline_max_calls", 0)
        await client.post(url, json={}, headers=h)
        await run_jobs()
    scan = (await client.get(url, headers=h)).json()
    assert "were not read" in scan["problems"][0]["note"]
    assert await deadlines(client, h, matter_id=mid) == []

    [doc] = (await client.get(f"/v1/matters/{mid}/documents", headers=h)).json()
    await client.post(url, json={"document_ids": [doc["id"]]}, headers=h)
    await run_jobs()
    assert (await client.get(url, headers=h)).json()["problems"] == []
    assert [d["kind"] for d in await deadlines(client, h, matter_id=mid)] == ["hearing"]
