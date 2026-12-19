"""Step 10: the admin's firm-wide register, sharing one contract, the terms summary, saved views, the clause
library, checking a draft against a playbook, and reminder e-mails."""

import io
import zipfile
from datetime import date, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient

from app.core import mail
from app.core.config import get_settings
from app.modules.contracts.dates import IST, today
from app.modules.contracts.reminders import send_due_reminders
from tests.conftest import World
from tests.test_contracts_api import RunJobs, scanned
from tests.test_drafts_api import create


async def contract(client: AsyncClient, world: World, matter: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A matter partner A alone is on, with one contract typed in by hand."""
    mid = str(matter["id"])
    end = today() + timedelta(days=40)
    r = await client.post(
        f"/v1/matters/{mid}/contracts",
        json={
            "title": "Warehouse lease",
            "parties": "Acme Limited and Zenith Private Limited",
            "expiry_date": end.isoformat(),
            "notice_count": 30,
            "notice_unit": "days",
            "renewal": "auto",
        },
        headers=world.partner_a.headers,
    )
    assert r.status_code == 201, r.text
    return mid, r.json()


# --------------------------------------------------------------------------- the admin's register


async def test_admins_read_every_contract_but_change_none(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    mid, _ = await scanned(client, world, new_matter, run_jobs)
    a = world.admin_a.headers
    assert (await client.get(f"/v1/matters/{mid}", headers=a)).status_code == 404  # still not on the matter
    mine = (await client.get("/v1/contracts", params={"matter_id": mid}, headers=a)).json()
    [c] = mine
    assert c["access"] == "firm_admin" and not c["can_edit"] and c["document_id"] is None
    detail = (await client.get(f"/v1/contracts/{c['id']}", headers=a)).json()
    assert detail["deadlines"] and all(e["chunk_id"] is None for e in detail["evidence"].values())
    assert any(e["quote"] for e in detail["evidence"].values())  # the words are there, the passage is not
    assert all(d["chunk_id"] is None and d["document_id"] is None for d in detail["deadlines"])
    r = await client.patch(f"/v1/contracts/{c['id']}", json={"notes": "x"}, headers=a)
    assert r.status_code == 403 and "matter lead" in r.json()["detail"]
    deadlines = (await client.get("/v1/deadlines", params={"matter_id": mid}, headers=a)).json()
    assert deadlines and not any(d["can_edit"] for d in deadlines)
    assert (await client.get("/v1/deadlines/summary", headers=a)).json()["contracts"] >= 1
    # Another firm's admin-free partner sees nothing of it
    assert (await client.get(f"/v1/contracts/{c['id']}", headers=world.partner_b.headers)).status_code == 404


async def test_a_wall_keeps_an_admin_out_of_the_register(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    mid, c = await contract(client, world, new_matter)
    r = await client.post(
        f"/v1/matters/{mid}/walls",
        json={"user_id": str(world.admin_a.id), "reason": "Acted for the landlord before"},
        headers=world.admin_a.headers,
    )
    assert r.status_code == 201, r.text
    assert (await client.get(f"/v1/contracts/{c['id']}", headers=world.admin_a.headers)).status_code == 404
    ids = {x["id"] for x in (await client.get("/v1/contracts", headers=world.admin_a.headers)).json()}
    assert c["id"] not in ids


# --------------------------------------------------------------------------- sharing one contract


async def test_share_one_contract_with_a_colleague_off_the_matter(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    mid, c = await contract(client, world, new_matter)
    p, a = world.partner_a.headers, world.associate_a.headers
    assert (await client.get(f"/v1/contracts/{c['id']}", headers=a)).status_code == 404

    share = {"user_id": str(world.associate_a.id), "note": "For the renewal call"}
    r = await client.post(f"/v1/contracts/{c['id']}/shares", json=share, headers=p)
    assert r.status_code == 201, r.text
    [s] = r.json()["shares"]
    assert s["user"]["id"] == str(world.associate_a.id) and s["note"] == "For the renewal call"
    # Sharing again changes the share rather than adding a second one
    again = {**share, "note": None, "expires_on": str(date.today() + timedelta(days=30))}
    r = await client.post(f"/v1/contracts/{c['id']}/shares", json=again, headers=p)
    [s] = r.json()["shares"]
    assert s["note"] == "For the renewal call" and s["expires_on"] == again["expires_on"] and not s["expired"]

    seen = (await client.get(f"/v1/contracts/{c['id']}", headers=a)).json()
    assert seen["access"] == "shared" and not seen["can_edit"] and seen["shares"] == []
    assert {d["kind"] for d in seen["deadlines"]} >= {"expiry", "renewal_notice"}
    assert c["id"] in {x["id"] for x in (await client.get("/v1/contracts", headers=a)).json()}
    assert any(d["contract_id"] == c["id"] for d in (await client.get("/v1/deadlines", headers=a)).json())
    assert (await client.get(f"/v1/matters/{mid}", headers=a)).status_code == 404  # the matter stays closed
    r = await client.patch(f"/v1/contracts/{c['id']}", json={"notes": "x"}, headers=a)
    assert r.status_code == 403
    r = await client.post(
        f"/v1/contracts/{c['id']}/shares", json={"user_id": str(world.paralegal_a.id)}, headers=a
    )
    assert r.status_code == 403  # those it was shared with do not pass it on

    # Not with someone walled off the matter
    r = await client.post(
        f"/v1/matters/{mid}/walls",
        json={"user_id": str(world.paralegal_a.id), "reason": "Conflict check hit"},
        headers=world.admin_a.headers,
    )
    assert r.status_code == 201
    r = await client.post(
        f"/v1/contracts/{c['id']}/shares", json={"user_id": str(world.paralegal_a.id)}, headers=p
    )
    assert r.status_code == 422 and "walled" in r.json()["detail"]

    r = await client.delete(f"/v1/contracts/{c['id']}/shares/{world.associate_a.id}", headers=p)
    assert r.status_code == 200 and r.json()["shares"] == []
    assert (await client.get(f"/v1/contracts/{c['id']}", headers=a)).status_code == 404


# --------------------------------------------------------------------------- terms summary


async def test_terms_summary_in_word(client: AsyncClient, world: World, new_matter: dict[str, Any]) -> None:
    _, c = await contract(client, world, new_matter)
    r = await client.get(f"/v1/contracts/{c['id']}/summary.docx", headers=world.partner_a.headers)
    assert r.status_code == 200, r.text
    assert "terms%20summary.docx" in r.headers["content-disposition"]
    xml = zipfile.ZipFile(io.BytesIO(r.content)).read("word/document.xml").decode()
    for words in ("Warehouse lease", "Acme Limited and Zenith Private Limited", "30 days; give notice by",
                  "Terms checked against the document by", "Last day to give notice"):  # fmt: skip
        assert words in xml, words


# --------------------------------------------------------------------------- saved views


async def test_saved_views_are_yours_unless_shared(client: AsyncClient, world: World) -> None:
    a, p = world.associate_a.headers, world.partner_a.headers
    body = {"name": "My overdue", "page": "deadlines", "filters": {"view": "overdue"}}
    mine = (await client.post("/v1/views", json=body, headers=a)).json()
    team = (
        await client.post("/v1/views", json={**body, "name": "Team renewals", "shared": True}, headers=a)
    ).json()
    theirs = {
        v["id"]: v for v in (await client.get("/v1/views", params={"page": "deadlines"}, headers=p)).json()
    }
    assert team["id"] in theirs and mine["id"] not in theirs and not theirs[team["id"]]["mine"]
    assert (await client.patch(f"/v1/views/{team['id']}", json={"name": "x"}, headers=p)).status_code == 403
    assert (await client.patch(f"/v1/views/{mine['id']}", json={"name": "x"}, headers=p)).status_code == 404
    r = await client.patch(
        f"/v1/views/{mine['id']}", json={"filters": {"view": "7"}, "shared": True}, headers=a
    )
    assert r.status_code == 200 and r.json()["filters"] == {"view": "7"} and r.json()["shared"]
    assert (await client.delete(f"/v1/views/{mine['id']}", headers=a)).status_code == 204
    too_many = {**body, "filters": {f"k{i}": i for i in range(21)}}
    assert (await client.post("/v1/views", json=too_many, headers=a)).status_code == 422
    other_firm = {v["id"] for v in (await client.get("/v1/views", headers=world.partner_b.headers)).json()}
    assert team["id"] not in other_firm


# --------------------------------------------------------------------------- clause library


async def test_clause_library(client: AsyncClient, world: World) -> None:
    p, a = world.partner_a.headers, world.associate_a.headers
    clause = {"title": "Escrow", "category": "Payment", "body": "The price shall be paid into [escrow]."}
    assert (await client.post("/v1/clauses", json=clause, headers=a)).status_code == 403
    r = await client.post("/v1/clauses/starter", headers=p)
    assert r.status_code in (201, 409)  # the library may already be filled by an earlier run
    made = (await client.post("/v1/clauses", json=clause, headers=p)).json()
    assert made["can_edit"]
    found = (await client.get("/v1/clauses", params={"q": "escrow"}, headers=a)).json()
    assert made["id"] in {c["id"] for c in found} and not found[0]["can_edit"]
    arbitration = (
        await client.get("/v1/clauses", params={"q": "Arbitration and Conciliation"}, headers=a)
    ).json()
    assert arbitration and arbitration[0]["category"] == "Dispute resolution"
    r = await client.patch(f"/v1/clauses/{made['id']}", json={"guidance": "Only for share sales"}, headers=p)
    assert r.status_code == 200 and r.json()["guidance"] == "Only for share sales"
    assert (await client.delete(f"/v1/clauses/{made['id']}", headers=p)).status_code == 204
    assert made["id"] not in {c["id"] for c in (await client.get("/v1/clauses", headers=a)).json()}
    assert (await client.post("/v1/clauses/starter", headers=p)).status_code == 409
    assert made["id"] not in {
        c["id"] for c in (await client.get("/v1/clauses", headers=world.partner_b.headers)).json()
    }


async def test_check_a_draft_against_a_playbook(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    mid = str(new_matter["id"])
    p = world.partner_a.headers
    book = (await client.post("/v1/playbooks", json={"from_template": "spa-buyer"}, headers=p)).json()
    text = (
        "SHARE PURCHASE AGREEMENT\n"
        "1. Termination. Either party may terminate this agreement on 30 days written notice.\n"
        "2. Liability. The cap on the seller's liability is 10% of the consideration.\n"
    )
    d = await create(client, mid, p, content=text)
    r = await client.post(
        f"/v1/drafts/{d['id']}/clause-check", json={"playbook_id": book["id"], "side": "buyer"}, headers=p
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["playbook_name"] == book["name"] and len(out["clauses"]) == len(book["clauses"])
    rows = {c["key"]: c for c in out["clauses"]}
    assert rows["termination"]["position"] != "missing" and rows["termination"]["quote_found"] is True
    assert sum(out["counts"].values()) == len(book["clauses"]) and not out["truncated"]
    r = await client.post(
        f"/v1/drafts/{d['id']}/clause-check",
        json={"playbook_id": book["id"]},
        headers=world.partner_b.headers,
    )
    assert r.status_code == 404


# --------------------------------------------------------------------------- reminders


async def test_one_reminder_a_day_to_whoever_the_deadline_needs(
    client: AsyncClient, world: World, new_matter: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    mid = str(new_matter["id"])
    p = world.partner_a.headers
    r = await client.post(
        f"/v1/matters/{mid}/members",
        json={"user_id": str(world.associate_a.id), "matter_role": "member"},
        headers=p,
    )
    assert r.status_code == 201
    due = today() + timedelta(days=2)
    for title, who in (("File reply to notice", str(world.associate_a.id)), ("Pay stamp duty", None)):
        r = await client.post(
            f"/v1/matters/{mid}/deadlines",
            json={"title": title, "kind": "filing", "due_date": due.isoformat(), "assigned_to": who},
            headers=p,
        )
        assert r.status_code == 201, r.text

    settings = get_settings()
    monkeypatch.setattr(settings, "mail_backend", "none")
    assert await send_due_reminders() == 0  # mail off
    monkeypatch.setattr(settings, "mail_backend", "fake")
    early = datetime.now(IST).replace(hour=max(0, settings.reminder_hour - 1), minute=0)
    if settings.reminder_hour > 0:
        assert await send_due_reminders(early) == 0  # before the morning hour
    mail.OUTBOX.clear()
    morning = datetime.now(IST).replace(hour=settings.reminder_hour, minute=5)
    await send_due_reminders(morning)
    to = {m.to: m for m in mail.OUTBOX}
    assoc, lead = to[world.associate_a.email], to[world.partner_a.email]
    assert "File reply to notice" in assoc.text and "Pay stamp duty" not in assoc.text
    assert "Pay stamp duty" in lead.text and "in 2 days" in lead.text and new_matter["title"] in lead.html
    mail.OUTBOX.clear()
    await send_due_reminders(morning)
    assert world.associate_a.email not in {m.to for m in mail.OUTBOX}  # once a day


def test_reminder_lines_do_not_repeat_themselves() -> None:
    from app.modules.contracts.models import Deadline
    from app.modules.contracts.reminders import _link, _what

    notice = Deadline(kind="renewal_notice", title="Last day to give notice: Saket showroom lease")
    assert _what(notice, "Saket showroom lease") == ("Last day to give notice: Saket showroom lease", None)
    pay = Deadline(kind="payment", title="Pay balance security deposit")
    assert _what(pay, "Saket showroom lease") == (
        "Payment: Pay balance security deposit",
        "Saket showroom lease",
    )
    assert _link("https://legal.example.in") == "https://legal.example.in/ui/"
    assert _link("https://legal.example.in/ui/") == "https://legal.example.in/ui/"
    assert _link(None) is None
    from app.modules.contracts.summary import _what as summary_what

    assert summary_what("renewal_notice", "Last day to give notice: X") == "Last day to give notice: X"
    assert summary_what("payment", "Pay deposit") == "Payment: Pay deposit"
