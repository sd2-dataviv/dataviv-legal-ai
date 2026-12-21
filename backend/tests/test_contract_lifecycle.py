"""Gaps A2-A5, B1-B7, B9-B11, C9, C10, C14, C16, C17: a contract from draft to signature and after, and the
figures, reminders, sharing and questions built on it."""

import io
import uuid
import zipfile
from datetime import UTC, date, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import select

from app.core import mail
from app.core.config import get_settings
from app.core.models import Job
from app.db.session import tenant_session
from app.modules.contracts.autoread import sweep
from app.modules.contracts.dates import IST, today
from app.modules.contracts.models import ContractShare, Deadline, ReminderSend
from app.modules.contracts.reminders import send_due_reminders
from tests.conftest import World
from tests.test_contracts_api import RunJobs, agreement
from tests.test_drafts_api import create, team
from tests.test_esign import signers, simulate
from tests.test_vault_api import upload


def ahead(days: int) -> date:
    return today() + timedelta(days=days)


async def contract(
    client: AsyncClient, h: dict[str, str], mid: str, title: str = "Warehouse lease", **body: Any
) -> dict[str, Any]:
    r = await client.post(f"/v1/matters/{mid}/contracts", json={"title": title, **body}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def own(c: dict[str, Any], status: str = "open") -> dict[str, dict[str, Any]]:
    return {d["kind"]: d for d in c["deadlines"] if d["source"] == "contract" and d["status"] == status}


async def insights(client: AsyncClient, h: dict[str, str], **params: Any) -> dict[str, Any]:
    r = await client.get("/v1/insights", params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


# --------------------------------------------------------------------------- deadlines keep their history


async def test_a_renewal_keeps_who_closed_the_old_terms_dates(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    """B1: recording a renewal used to reuse the deadline rows and wipe who had closed them."""
    mid = str(new_matter["id"])
    h = world.partner_a.headers
    c = await contract(
        client, h, mid, expiry_date=str(ahead(40)), notice_count=30, notice_unit="days", renewal="auto"
    )
    notice = own(c)["renewal_notice"]
    r = await client.patch(f"/v1/deadlines/{notice['id']}", json={"status": "done"}, headers=h)
    assert r.status_code == 200

    r = await client.post(f"/v1/contracts/{c['id']}/renew", json={"expiry_date": str(ahead(405))}, headers=h)
    assert r.status_code == 200, r.text
    c = r.json()
    done = [d for d in c["deadlines"] if d["status"] == "done"]
    assert {d["kind"] for d in done} == {"renewal_notice", "expiry"}  # the old term's two dates, closed
    assert all(d["closed_by"]["id"] == str(world.partner_a.id) for d in done)
    assert own(c)["expiry"]["due_date"] == str(ahead(405))
    assert own(c)["renewal_notice"]["due_date"] == str(ahead(375))
    assert [e["kind"] for e in c["events"]] == ["registered", "renewed"]
    assert c["events"][1]["by"]["id"] == str(world.partner_a.id)

    # a renewal must move the end date forward
    r = await client.post(f"/v1/contracts/{c['id']}/renew", json={"expiry_date": str(ahead(30))}, headers=h)
    assert r.status_code == 422


async def test_a_termination_from_a_later_day_keeps_the_contract_live_until_then(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    """B3: a future termination used to remove every deadline and leave the contract Active."""
    mid = str(new_matter["id"])
    h = world.partner_a.headers
    c = await contract(
        client, h, mid, expiry_date=str(ahead(300)), notice_count=60, notice_unit="days", renewal="auto"
    )
    r = await client.post(f"/v1/contracts/{c['id']}/end", json={"terminated_on": str(ahead(20))}, headers=h)
    assert r.status_code == 200, r.text
    c = r.json()
    assert (c["state"], c["ends_on"], c["days_left"], c["notice_deadline"]) == (
        "expiring",
        str(ahead(20)),
        20,
        None,
    )
    ends = own(c)["expiry"]
    assert ends["due_date"] == str(ahead(20)) and ends["title"].endswith("ends (terminated)")
    assert "renewal_notice" not in own(c)
    month = ahead(20).replace(day=1).isoformat()
    s = await insights(client, h, matter_id=mid)
    assert next(m for m in s["endings"] if m["month"] == month)["contracts_ending"] == 1
    assert s["by_state"]["expiring"] == 1


async def test_a_notice_date_already_gone_shows_as_overdue(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    """B4: an auto-renewing contract whose last day for notice has passed looked fine."""
    mid = str(new_matter["id"])
    h = world.partner_a.headers
    c = await contract(
        client, h, mid, expiry_date=str(ahead(20)), notice_count=60, notice_unit="days", renewal="auto"
    )
    notice = own(c)["renewal_notice"]
    assert notice["due_date"] == str(ahead(-40)) and notice["urgency"] == "overdue"
    s = (await client.get("/v1/deadlines/summary", params={"matter_id": mid}, headers=h)).json()
    assert s["overdue"] == 1


# --------------------------------------------------------------------------- lifecycle and data model


async def test_contracts_in_progress_are_on_the_register_with_type_owner_and_value(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    """A3, A5, C16: stage, type, owner, counterparty and amount; filters on all of them."""
    mid = await team(client, world, new_matter)
    h = world.partner_a.headers
    nda = await contract(
        client,
        h,
        mid,
        "Mutual NDA with Lotus",
        stage="in_review",
        contract_type="nda",
        counterparty="Lotus Holdings",
        owner_id=str(world.associate_a.id),
        department="Corporate",
        expiry_date=str(ahead(30)),
    )
    assert (nda["state"], nda["stage"], nda["deadlines"]) == ("pending", "in_review", [])  # nothing binds yet
    assert nda["owner"]["id"] == str(world.associate_a.id) and nda["client"] == new_matter["client_name"]
    lease = await contract(
        client, h, mid, "Showroom lease", contract_type="lease", amount="240000", expiry_date=str(ahead(200))
    )
    assert (lease["amount"], lease["currency"], lease["owner"]["id"]) == (
        "240000.00",
        "INR",
        str(world.partner_a.id),
    )

    async def titles(**params: Any) -> set[str]:
        r = await client.get("/v1/contracts", params={"matter_id": mid, **params}, headers=h)
        assert r.status_code == 200, r.text
        return {c["title"] for c in r.json()}

    assert await titles(stage="in_review") == {"Mutual NDA with Lotus"}
    assert await titles(contract_type="lease") == {"Showroom lease"}
    assert await titles(owner_id=str(world.associate_a.id)) == {"Mutual NDA with Lotus"}
    assert await titles(min_amount="100000") == {"Showroom lease"}
    assert await titles(q="lotus") == {"Mutual NDA with Lotus"}
    assert await titles(client=str(new_matter["client_name"])[:4]) == {
        "Mutual NDA with Lotus",
        "Showroom lease",
    }
    assert await titles(ends_from=str(ahead(100)), ends_to=str(ahead(300))) == {"Showroom lease"}
    mine = await client.get("/v1/contracts", params={"mine": True}, headers=world.associate_a.headers)
    mine_titles = {c["title"] for c in mine.json()}  # other tests may give the associate contracts too
    assert "Mutual NDA with Lotus" in mine_titles and "Showroom lease" not in mine_titles

    s = (await client.get("/v1/deadlines/summary", params={"matter_id": mid}, headers=h)).json()
    assert (s["contracts"], s["contracts_pending"]) == (2, 1)
    i = await insights(client, h, matter_id=mid)
    assert i["by_stage"]["in_review"] == 1 and i["by_stage"]["signed"] == 1
    assert [(b["key"], b["contracts"], b["amounts"]) for b in i["by_type"]] == [
        ("lease", 1, {"INR": 240000.0})
    ]
    assert i["amounts"] == {"INR": 240000.0}

    # Signing it by hand starts its dates and counts as a closure for whoever recorded it
    r = await client.patch(f"/v1/contracts/{nda['id']}", json={"stage": "signed"}, headers=h)
    nda = r.json()
    assert (nda["state"], nda["signed_on"]) == ("expiring", str(today())) and "expiry" in own(nda)
    assert [e["kind"] for e in nda["events"]] == ["registered", "signed"]
    i = await insights(client, h, matter_id=mid)
    assert (i["contracts_signed"], i["contracts_closed"]) == (1, 1)
    me = next(x for x in i["people"] if x["user_id"] == str(world.partner_a.id))
    assert me["contracts_closed"] == 1

    r = await client.post(
        f"/v1/matters/{mid}/contracts", json={"title": "x", "owner_id": str(world.partner_b.id)}, headers=h
    )
    assert r.status_code == 422  # the owner is someone in this firm


async def test_a_signed_envelope_puts_the_contract_on_the_register_and_reads_it(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    """A2: a contract followed through its draft moves with it, and is read for dates once signed."""
    mid = await team(client, world, new_matter)
    member, lead = world.associate_a.headers, world.partner_a.headers
    d = await create(
        client, mid, member, title="Supply agreement", kind="other", content=agreement().decode()
    )
    c = await contract(client, member, mid, "Supply agreement", draft_id=d["id"])
    assert c["stage"] == "drafting" and c["draft_id"] == d["id"]

    r = await client.post(
        f"/v1/drafts/{d['id']}/review", json={"reviewer_id": str(world.partner_a.id)}, headers=member
    )
    assert r.status_code == 200
    detail = (await client.get(f"/v1/contracts/{c['id']}", headers=member)).json()
    assert detail["stage"] == "in_review"
    await client.post(f"/v1/drafts/{d['id']}/review/decision", json={"decision": "approve"}, headers=lead)
    assert (await client.get(f"/v1/contracts/{c['id']}", headers=member)).json()["stage"] == "approved"
    r = await client.post(
        f"/v1/drafts/{d['id']}/signatures",
        json={"signers": signers(world), "confirm_not_excluded": True},
        headers=lead,
    )
    assert r.status_code == 201, r.text
    sig = r.json()
    assert (await client.get(f"/v1/contracts/{c['id']}", headers=member)).json()[
        "stage"
    ] == "out_for_signature"
    await simulate(client, sig["id"], lead, "sign_next")
    sig = await simulate(client, sig["id"], lead, "sign_next")
    assert sig["status"] == "completed"

    c = (await client.get(f"/v1/contracts/{c['id']}", headers=member)).json()
    assert (c["stage"], c["document_id"], c["signed_on"]) == (
        "signed",
        sig["signed_document_id"],
        str(today()),
    )
    assert [e["kind"] for e in c["events"]] == ["registered", "signed"]

    # Nobody presses "Find contracts and dates": the worker queues the signed copy once it is indexed
    await run_jobs()
    await sweep()

    async def queued() -> list[list[str]]:
        async with tenant_session(world.firm_a) as db:
            jobs = (
                await db.scalars(
                    select(Job).where(Job.matter_id == uuid.UUID(mid), Job.kind == "deadline_scan")
                )
            ).all()
            return [j.payload["document_ids"] for j in jobs]

    assert await queued() == [[sig["signed_document_id"]]]
    await sweep()
    assert len(await queued()) == 1  # queued once
    await run_jobs()
    scan = (await client.get(f"/v1/matters/{mid}/deadline-scan", headers=member)).json()
    assert scan["read"] >= 1
    c = (await client.get(f"/v1/contracts/{c['id']}", headers=member)).json()
    assert c["parties"] and c["expiry_date"]  # read from the signed copy


# --------------------------------------------------------------------------- honest team figures


async def test_team_figures_count_contract_work_once_and_lateness_honestly(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    """A4, B5, B6, B7."""
    mid = str(new_matter["id"])
    h = world.partner_a.headers
    c = await contract(client, h, mid, expiry_date=str(ahead(200)), notice_count=30, notice_unit="days")
    r = await client.post(f"/v1/contracts/{c['id']}/confirm", headers=h)
    assert r.status_code == 200
    i = await insights(client, h, matter_id=mid)
    me = next(x for x in i["people"] if x["user_id"] == str(world.partner_a.id))
    assert me["checked"] == 1  # the contract, not again for each of its two dates (B5)

    # A hearing is not contract work (B6)
    hearing = await client.post(
        f"/v1/matters/{mid}/deadlines",
        json={"title": "Hearing", "kind": "hearing", "due_date": str(ahead(3))},
        headers=h,
    )
    await client.patch(f"/v1/deadlines/{hearing.json()['id']}", json={"status": "done"}, headers=h)
    # One payment done on time, two overdue and open (B7)
    for title, due in (("First instalment", ahead(5)), ("Late 1", ahead(-3)), ("Late 2", ahead(-2))):
        r = await client.post(
            f"/v1/matters/{mid}/deadlines",
            json={"title": title, "kind": "payment", "due_date": str(due), "contract_id": c["id"]},
            headers=h,
        )
        if title == "First instalment":
            await client.patch(f"/v1/deadlines/{r.json()['id']}", json={"status": "done"}, headers=h)
    i = await insights(client, h, matter_id=mid)
    assert (i["closed"], i["closed_on_time"], i["late"]) == (1, 1, 2)
    assert i["on_time_rate"] == round(1 / 3, 3)
    assert i["contracts_closed"] == 0  # a deadline done is not a contract closed (A4)


async def test_a_contract_shared_with_you_is_on_your_dashboard(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    """B10."""
    mid = str(new_matter["id"])
    c = await contract(client, world.partner_a.headers, mid, expiry_date=str(ahead(30)), renewal="none")
    a = world.associate_a.headers
    before = await insights(client, a)
    r = await client.post(
        f"/v1/contracts/{c['id']}/shares",
        json={"user_id": str(world.associate_a.id)},
        headers=world.partner_a.headers,
    )
    assert r.status_code == 201
    after = await insights(client, a)
    assert (
        after["contracts"] == before["contracts"] + 1
        and after["shared_contracts"] == before["shared_contracts"] + 1
    )
    assert after["by_state"]["expiring"] == before["by_state"]["expiring"] + 1


# --------------------------------------------------------------------------- sharing


async def test_shares_go_to_several_people_end_on_a_date_and_may_include_the_document(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    """C17."""
    mid = str(new_matter["id"])
    p = world.partner_a.headers
    res = await upload(client, mid, p, ("lease.txt", agreement()))
    await run_jobs()
    doc = res["files"][0]["document_id"]
    c = await contract(client, p, mid, document_id=doc, expiry_date=str(ahead(90)))
    body = {
        "user_ids": [str(world.associate_a.id), str(world.paralegal_a.id)],
        "expires_on": str(ahead(7)),
        "can_open_document": True,
    }
    r = await client.post(f"/v1/contracts/{c['id']}/shares", json=body, headers=p)
    assert r.status_code == 201, r.text
    assert {s["user"]["id"] for s in r.json()["shares"]} == set(body["user_ids"])

    a = world.associate_a.headers
    seen = (await client.get(f"/v1/contracts/{c['id']}", headers=a)).json()
    assert seen["access"] == "shared" and seen["shared_until"] == str(ahead(7)) and seen["can_open_document"]
    f = await client.get(f"/v1/contracts/{c['id']}/document", headers=a)
    assert f.status_code == 200 and b"SERVICE AGREEMENT" in f.content
    assert (await client.get(f"/v1/documents/{doc}", headers=a)).status_code == 404  # the matter stays closed
    shared = (await client.get("/v1/contracts", params={"shared": True}, headers=a)).json()
    assert c["id"] in {x["id"] for x in shared} and all(x["access"] == "shared" for x in shared)

    # without document access, the contract only
    r = await client.post(
        f"/v1/contracts/{c['id']}/shares", json={"user_id": str(world.associate_a.id)}, headers=p
    )
    assert (await client.get(f"/v1/contracts/{c['id']}/document", headers=a)).status_code == 404

    # a share in the past is refused; an expired one stops working
    r = await client.post(
        f"/v1/contracts/{c['id']}/shares",
        json={"user_id": str(world.associate_a.id), "expires_on": str(ahead(-1))},
        headers=p,
    )
    assert r.status_code == 422
    async with tenant_session(world.firm_a) as db:
        share = await db.scalar(
            select(ContractShare).where(
                ContractShare.user_id == world.associate_a.id, ContractShare.contract_id == uuid.UUID(c["id"])
            )
        )
        assert share is not None
        share.expires_on = ahead(-1)
    assert (await client.get(f"/v1/contracts/{c['id']}", headers=a)).status_code == 404
    listed = (await client.get(f"/v1/contracts/{c['id']}", headers=p)).json()["shares"]
    assert next(s for s in listed if s["user"]["id"] == str(world.associate_a.id))["expired"]


# --------------------------------------------------------------------------- reminders


async def test_reminders_fall_back_to_the_lead_and_say_what_nobody_checked(
    client: AsyncClient, world: World, new_matter: dict[str, Any], monkeypatch: Any
) -> None:
    """B2, B11."""
    mid = await team(client, world, new_matter)
    p = world.partner_a.headers
    r = await client.post(
        f"/v1/matters/{mid}/deadlines",
        json={
            "title": "Pay the deposit",
            "kind": "payment",
            "due_date": str(ahead(1)),
            "assigned_to": str(world.associate_a.id),
        },
        headers=p,
    )
    assert r.status_code == 201
    async with tenant_session(world.firm_a) as db:  # as if the model had read it and nobody checked
        d = await db.get(Deadline, uuid.UUID(r.json()["id"]))
        assert d is not None
        d.confirmed_by = d.confirmed_at = None
    r = await client.post(
        f"/v1/matters/{mid}/walls",
        json={"user_id": str(world.associate_a.id), "reason": "Conflict found"},
        headers=world.admin_a.headers,
    )
    assert r.status_code == 201, r.text

    async with tenant_session(world.firm_a) as db:  # earlier tests may have sent today's e-mail already
        for row in (await db.scalars(select(ReminderSend))).all():
            row.status = "failed"
    settings = get_settings()
    monkeypatch.setattr(settings, "mail_backend", "fake")
    mail.OUTBOX.clear()
    await send_due_reminders(datetime.now(IST).replace(hour=23).astimezone(UTC))
    to = {m.to: m for m in mail.OUTBOX}
    walled = to.get(world.associate_a.email)
    assert walled is None or "Pay the deposit" not in walled.text  # walled off: nothing about the matter
    lead = to[world.partner_a.email]
    assert (
        "Pay the deposit" in lead.text
        and "NOT CHECKED" in lead.text
        and "read from a document by AI" in lead.text
    )
    assert "Not checked: read by AI" in lead.html


# --------------------------------------------------------------------------- bulk intake


async def test_import_a_register_from_excel_and_csv(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    """C10."""
    mid = str(new_matter["id"])
    h = world.partner_a.headers
    csv = (
        "Contract,Counterparty,Type,Start date,End date,Renewal,Notice,Amount,Owner,Department\n"
        f"Office lease,Meridian Estates,Lease,01/04/2026,{ahead(300):%d/%m/%Y},Automatic,3 months,"
        f"120000,{world.associate_a.email},Admin\n"
        "Cleaning services,Sparkle,Service agreement,,,,30 days,,,\n"
        "Broken row,X,,not a date,,,,,,\n"
    ).encode()
    r = await client.post(
        f"/v1/matters/{mid}/contracts/import", files={"file": ("register.csv", csv, "text/csv")}, headers=h
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["added"], out["skipped"], out["errors"]) == (2, 0, 1)
    assert "not a date" in out["rows"][2]["message"]
    [lease] = (await client.get("/v1/contracts", params={"matter_id": mid, "q": "Office"}, headers=h)).json()
    assert (lease["contract_type"], lease["counterparty"], lease["renewal"]) == (
        "lease",
        "Meridian Estates",
        "auto",
    )
    assert (lease["notice_count"], lease["notice_unit"], lease["amount"]) == (3, "months", "120000.00")
    assert lease["owner"]["id"] == str(world.associate_a.id) and lease["effective_date"] == "2026-04-01"

    # The same rows again are skipped; an Excel workbook works the same way
    again = await client.post(
        f"/v1/matters/{mid}/contracts/import", files={"file": ("register.csv", csv, "text/csv")}, headers=h
    )
    assert again.json()["skipped"] == 2
    xlsx = workbook([["Title", "Ends", "Value"], ["Software licence", 46387.0, "Rs. 50,000 a year"]])
    r = await client.post(
        f"/v1/matters/{mid}/contracts/import",
        files={"file": ("register.xlsx", xlsx, "application/zip")},
        headers=h,
    )
    assert r.status_code == 200 and r.json()["added"] == 1, r.text
    [lic] = (await client.get("/v1/contracts", params={"matter_id": mid, "q": "licence"}, headers=h)).json()
    assert lic["expiry_date"] == "2026-12-31" and lic["value"] == "Rs. 50,000 a year"

    viewer = await client.post(
        f"/v1/matters/{mid}/contracts/import",
        files={"file": ("register.csv", csv, "text/csv")},
        headers=world.paralegal_a.headers,
    )
    assert viewer.status_code == 404  # not on the matter


def workbook(rows: list[list[Any]]) -> bytes:
    """The smallest .xlsx the importer reads: inline strings and numbers."""

    def cell(ref: str, v: Any) -> str:
        if isinstance(v, str):
            return f'<c r="{ref}" t="inlineStr"><is><t>{v}</t></is></c>'
        return f'<c r="{ref}"><v>{v}</v></c>'

    body = "".join(
        f'<row r="{i + 1}">' + "".join(cell(f"{chr(65 + j)}{i + 1}", v) for j, v in enumerate(r)) + "</row>"
        for i, r in enumerate(rows)
    )
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "xl/workbook.xml",
            f'<workbook {ns} {rel}><sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="worksheet"/></Relationships>',
        )
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{body}</sheetData></worksheet>")
    return buf.getvalue()


async def test_read_every_matter_at_once(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    """C10: one press reads the unread documents of every matter you can change."""
    mid = str(new_matter["id"])
    h = world.partner_a.headers
    await upload(client, mid, h, ("agreement.txt", agreement()))
    await run_jobs()
    r = await client.post("/v1/deadline-scan", headers=h)
    assert r.status_code == 202, r.text
    assert r.json()["documents"] >= 1 and r.json()["matters"] >= 1
    again = (await client.post("/v1/deadline-scan", headers=h)).json()
    assert again["busy"] >= 1  # still queued
    await run_jobs()
    assert (await client.get(f"/v1/matters/{mid}/deadline-scan", headers=h)).json()["unread"] == 0


# --------------------------------------------------------------------------- talking to contracts


async def test_ask_reads_the_documents_and_keeps_the_conversation(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    """C9, C14."""
    mid = str(new_matter["id"])
    h = world.partner_a.headers
    res = await upload(client, mid, h, ("services.txt", agreement()))
    await run_jobs()
    c = await contract(client, h, mid, "Zenith services", document_id=res["files"][0]["document_id"])

    r = await client.post(
        "/v1/contracts/ask",
        json={"question": "What notice is needed to stop renewal?", "matter_id": mid},
        headers=h,
    )
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["documents_read"] == 1 and first["sources"][0]["contract_id"] == c["id"]
    assert any("sixty days notice" in q["text"] for q in first["sources"][0]["quotes"])

    r = await client.post(
        "/v1/contracts/ask",
        json={"question": "And the fees?", "contract_id": c["id"], "thread_id": first["thread_id"]},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["thread_id"] == first["thread_id"]
    threads = (await client.get("/v1/contracts/ask/threads", headers=h)).json()
    assert threads[0]["thread_id"] == first["thread_id"] and threads[0]["turns"] == 2
    turns = (await client.get(f"/v1/contracts/ask/threads/{first['thread_id']}", headers=h)).json()
    assert [t["question"] for t in turns] == ["What notice is needed to stop renewal?", "And the fees?"]
    # someone else's conversation is not theirs to read
    other = await client.get(
        f"/v1/contracts/ask/threads/{first['thread_id']}", headers=world.associate_a.headers
    )
    assert other.status_code == 404

    clauses = (await client.get(f"/v1/contracts/{c['id']}/clauses", headers=h)).json()
    headings = [x["heading"] for x in clauses]
    assert [h for h in headings if h in ("TERM", "RENEWAL", "NOTICE", "FEES")] == [
        "TERM",
        "RENEWAL",
        "NOTICE",
        "FEES",
    ]
    term = next(x for x in clauses if x["heading"] == "TERM")
    assert term["number"] == "1" and term["chunk_id"]

    # Its text, to check against a playbook (C8); not for someone who may not open the document
    t = (await client.get(f"/v1/contracts/{c['id']}/text", headers=h)).json()
    assert "SERVICE AGREEMENT" in t["text"] and not t["truncated"]
    r = await client.post(
        f"/v1/contracts/{c['id']}/shares", json={"user_id": str(world.associate_a.id)}, headers=h
    )
    assert r.status_code == 201
    assert (
        await client.get(f"/v1/contracts/{c['id']}/text", headers=world.associate_a.headers)
    ).status_code == 404

    assert (
        await client.delete(f"/v1/contracts/ask/threads/{first['thread_id']}", headers=h)
    ).status_code == 204
    assert (await client.get(f"/v1/contracts/ask/threads/{first['thread_id']}", headers=h)).status_code == 404


# --------------------------------------------------------------------------- closed matters, approvers, test mode


async def test_a_closed_matters_contracts_and_dates_cannot_change(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    """C22 in the register: a closed matter's contracts are read only until it is reopened."""
    mid = str(new_matter["id"])
    h = world.partner_a.headers
    c = await contract(client, h, mid, expiry_date=str(ahead(90)))
    r = await client.post(f"/v1/matters/{mid}/close", json={}, headers=h)
    assert r.status_code == 200, r.text
    assert (await client.patch(f"/v1/contracts/{c['id']}", json={"notes": "x"}, headers=h)).status_code == 409
    r = await client.post(f"/v1/contracts/{c['id']}/renew", json={"expiry_date": str(ahead(400))}, headers=h)
    assert r.status_code == 409 and "closed" in r.json()["detail"]
    r = await client.post(
        f"/v1/matters/{mid}/deadlines",
        json={"title": "Pay", "kind": "payment", "due_date": str(ahead(3))},
        headers=h,
    )
    assert r.status_code == 409
    assert (await client.get(f"/v1/contracts/{c['id']}", headers=h)).status_code == 200  # still readable
    assert (await client.post(f"/v1/matters/{mid}/reopen", headers=h)).status_code == 200
    assert (await client.patch(f"/v1/contracts/{c['id']}", json={"notes": "x"}, headers=h)).status_code == 200


async def test_a_closed_matters_work_is_shown_read_only(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    """C22 on screen: found in the browser, a closed matter's draft still offered editing (saving was refused)."""
    mid = str(new_matter["id"])
    h = world.partner_a.headers
    c = await contract(client, h, mid, expiry_date=str(ahead(90)))
    r = await client.post(
        f"/v1/matters/{mid}/drafts", json={"title": "Letter", "kind": "other", "content": "Hello"}, headers=h
    )
    assert r.status_code == 201, r.text
    draft = r.json()["id"]

    async def editable() -> list[bool]:
        page = (await client.get(f"/v1/contracts/{c['id']}", headers=h)).json()
        listed = (await client.get("/v1/contracts", params={"matter_id": mid}, headers=h)).json()
        dates = (await client.get("/v1/deadlines", params={"matter_id": mid}, headers=h)).json()
        scan = (await client.get(f"/v1/matters/{mid}/deadline-scan", headers=h)).json()
        d = (await client.get(f"/v1/drafts/{draft}", headers=h)).json()
        assert dates, "the contract's dates are listed"
        return [
            page["can_edit"],
            *(x["can_edit"] for x in listed),
            *(x["can_edit"] for x in dates),
            scan["can_edit"],
            d["can_edit"],
        ]

    assert all(await editable())
    assert (await client.post(f"/v1/matters/{mid}/close", json={}, headers=h)).status_code == 200
    assert not any(await editable())
    assert (await client.post(f"/v1/matters/{mid}/reopen", headers=h)).status_code == 200
    assert all(await editable())


def test_paralegals_never_confirm_an_agents_action() -> None:
    """C21 for agents: a paralegal on the matter as a member still does not approve."""
    from types import SimpleNamespace

    from app.core.security import Principal
    from app.modules.agents.service import can_decide_agent

    approval: Any = SimpleNamespace(status="pending", required_role="matter_editor")
    run: Any = SimpleNamespace(created_by=uuid.uuid4())

    def who(role: str) -> Principal:
        return Principal(user_id=uuid.uuid4(), firm_id=uuid.uuid4(), role=role, email="x@y.in")  # type: ignore[arg-type]

    assert can_decide_agent(who("associate"), approval, run, "member")
    assert not can_decide_agent(who("paralegal"), approval, run, "member")
    assert not can_decide_agent(who("junior"), approval, run, "member")


def test_test_mode_signing_is_refused_on_a_live_server(monkeypatch: Any) -> None:
    """C19: DATAVIV_ESIGN_BACKEND=fake must not run in production."""
    import pytest

    from app.core import esign

    s = get_settings()
    monkeypatch.setattr(s, "esign_backend", "fake")
    monkeypatch.setattr(s, "env", "prod")
    with pytest.raises(esign.ESignError, match="not allowed on a live server"):
        esign.backend()
    monkeypatch.setattr(s, "env", "test")
    assert esign.backend() is not None


async def test_agents_can_read_the_matters_contract_register(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    """C14 for agents: a register tool, with the access of the person who started the run."""
    from app.core.security import Principal
    from app.modules.agents.tools import REGISTRY, RUNNERS, ListContracts, ToolContext

    mid = str(new_matter["id"])
    await contract(
        client, world.partner_a.headers, mid, "Showroom lease", expiry_date=str(ahead(60)), renewal="auto"
    )
    assert "list_contracts" in REGISTRY

    def ctx(who: Any) -> ToolContext:
        p = Principal(user_id=who.id, firm_id=who.firm_id, role=who.role, email=who.email)
        return ToolContext(world.firm_a, uuid.uuid4(), "test", uuid.UUID(mid), p, None, [], {}, uuid.uuid4())

    out = await RUNNERS["list_contracts"](ctx(world.partner_a), ListContracts())
    assert (
        "Showroom lease" in out.observation
        and "expiring" in out.observation
        and out.result == {"contracts": 1}
    )
    none = await RUNNERS["list_contracts"](ctx(world.partner_a), ListContracts(query="nothing like it"))
    assert none.observation.startswith("There are no contracts")


# --------------------------------------------------------------------------- after the drafting stream (A1, C5, C6)


async def notes(client: AsyncClient, h: dict[str, str]) -> list[dict[str, Any]]:
    r = await client.get("/v1/notifications", headers=h)
    assert r.status_code == 200, r.text
    return r.json()["items"]  # type: ignore[no-any-return]


async def test_a_contract_draft_is_on_the_register_from_the_start(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    mid = await team(client, world, new_matter)
    h = world.associate_a.headers
    d = await create(
        client,
        mid,
        h,
        kind="contract",
        title="Mutual NDA with Lotus",
        content="#. Confidentiality",
        contract_value="50000",
    )
    [c] = (await client.get("/v1/contracts", params={"matter_id": mid}, headers=h)).json()
    assert (c["title"], c["stage"], c["draft_id"], c["contract_type"]) == (
        "Mutual NDA with Lotus",
        "drafting",
        d["id"],
        "nda",
    )
    assert (c["amount"], c["owner"]["id"]) == ("50000.00", str(world.associate_a.id))
    await create(client, mid, h, kind="memo", title="Research note", content="Not a contract")
    assert len((await client.get("/v1/contracts", params={"matter_id": mid}, headers=h)).json()) == 1


async def test_shares_and_signatures_send_alerts(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    mid = await team(client, world, new_matter)
    p, a = world.partner_a.headers, world.associate_a.headers
    c = await contract(client, p, mid, "Warehouse lease", expiry_date=str(ahead(90)))
    outsider = world.admin_a  # not on the matter
    r = await client.post(
        f"/v1/contracts/{c['id']}/shares",
        json={"user_id": str(outsider.id), "note": "For the audit"},
        headers=p,
    )
    assert r.status_code == 201
    shared = [n for n in await notes(client, outsider.headers) if n["kind"] == "contract.shared"]
    assert shared and shared[0]["link"] == f"/contracts/{c['id']}" and shared[0]["body"] == "For the audit"

    d = await create(client, mid, a, kind="contract", title="Supply agreement", content="#. Supply")
    await client.post(
        f"/v1/drafts/{d['id']}/review", json={"reviewer_id": str(world.partner_a.id)}, headers=a
    )
    await client.post(f"/v1/drafts/{d['id']}/review/decision", json={"decision": "approve"}, headers=p)
    sig = (
        await client.post(
            f"/v1/drafts/{d['id']}/signatures",
            json={"signers": signers(world), "confirm_not_excluded": True},
            headers=p,
        )
    ).json()
    await simulate(client, sig["id"], p, "sign_next")
    await simulate(client, sig["id"], p, "sign_next")
    signed = [n for n in await notes(client, a) if n["kind"] == "draft.signed"]
    assert signed and "signed by everyone" in signed[0]["title"]


async def test_waiting_on_them_counts_every_approver(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    mid = await team(client, world, new_matter)
    a = world.associate_a.headers
    d = await create(client, mid, a, kind="contract", title="Licence", content="#. Licence")
    r = await client.post(
        f"/v1/drafts/{d['id']}/review", json={"reviewer_id": str(world.partner_a.id)}, headers=a
    )
    assert r.status_code == 200, r.text
    i = await insights(client, world.partner_a.headers, matter_id=mid)
    me = next(x for x in i["people"] if x["user_id"] == str(world.partner_a.id))
    assert me["waiting_on_them"] == 1
