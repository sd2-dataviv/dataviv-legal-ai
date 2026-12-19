"""Drafting and collaboration (gaps A1, C2-C6): contracts as matter drafts, Word in and out with tracked
changes, the draft markup, several approvers and firm rules, comment replies and @mentions, notifications, and
guest links for people outside the firm."""

import io
import re
import uuid
import zipfile
from datetime import date, timedelta
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import mail
from app.core.config import get_settings
from app.modules.drafts import guests, markup
from app.modules.notifications import mailer
from tests.conftest import SeedUser, World, _user
from tests.test_drafts_api import create, get, save, team
from tests.test_vault_api import RunJobs, upload

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


# --------------------------------------------------------------------------- helpers


async def notes(client: AsyncClient, user: SeedUser, about: str | None = None) -> list[dict[str, Any]]:
    r = await client.get("/v1/notifications", params={"limit": 200}, headers=user.headers)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    return [n for n in items if about is None or about in (n["link"] or "")]


async def second_partner(owner_engine: AsyncEngine, world: World, client: AsyncClient, mid: str) -> SeedUser:
    """Another partner of firm A, put on the matter as a partner."""
    p2 = await _user(owner_engine, world.firm_a, "partner", f"meera-{uuid.uuid4().hex[:6]}@sharma.in")
    r = await client.post(
        f"/v1/matters/{mid}/members",
        json={"user_id": str(p2.id), "matter_role": "partner"},
        headers=world.partner_a.headers,
    )
    assert r.status_code == 201, r.text
    return p2


def word(body: str, *, numbering: str = "", styles: str = "", comments: int = 0) -> bytes:
    """A small .docx: document.xml with this body, optional numbering, styles and comments parts."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
        if numbering:
            z.writestr("word/numbering.xml", f'<w:numbering xmlns:w="{W}">{numbering}</w:numbering>')
        if styles:
            z.writestr("word/styles.xml", f'<w:styles xmlns:w="{W}">{styles}</w:styles>')
        if comments:
            z.writestr(
                "word/comments.xml",
                f'<w:comments xmlns:w="{W}">'
                + "".join(f'<w:comment w:id="{i}"><w:p/></w:comment>' for i in range(comments))
                + "</w:comments>",
            )
    return buf.getvalue()


SUPPLY_BODY = (
    '<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr><w:r><w:t>SUPPLY AGREEMENT</w:t></w:r></w:p>'
    '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>'
    "<w:r><w:rPr><w:b/></w:rPr><w:t>Price.</w:t></w:r>"
    '<w:r><w:t xml:space="preserve"> The price is Rs. </w:t></w:r>'
    '<w:del w:id="1" w:author="Zenith"><w:r><w:delText>5,00,000</w:delText></w:r></w:del>'
    '<w:ins w:id="2" w:author="Zenith"><w:r><w:t>6,00,000</w:t></w:r></w:ins><w:r><w:t>.</w:t></w:r></w:p>'
    '<w:p><w:pPr><w:numPr><w:ilvl w:val="1"/><w:numId w:val="1"/></w:numPr></w:pPr>'
    "<w:r><w:t>Payment within 30 days.</w:t></w:r></w:p>"
    '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="2"/></w:numPr></w:pPr>'
    "<w:r><w:t>first item</w:t></w:r></w:p>"
    "<w:tbl><w:tr><w:tc><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Item</w:t></w:r></w:p></w:tc>"
    "<w:tc><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Price</w:t></w:r></w:p></w:tc></w:tr>"
    "<w:tr><w:tc><w:p><w:r><w:t>Steel</w:t></w:r></w:p></w:tc>"
    "<w:tc><w:p><w:r><w:t>100 | 200</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
)
SUPPLY_NUMBERING = (
    '<w:abstractNum w:abstractNumId="10"><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/></w:lvl>'
    '<w:lvl w:ilvl="1"><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum>'
    '<w:abstractNum w:abstractNumId="11"><w:lvl w:ilvl="0"><w:numFmt w:val="lowerLetter"/></w:lvl></w:abstractNum>'
    '<w:num w:numId="1"><w:abstractNumId w:val="10"/></w:num><w:num w:numId="2"><w:abstractNumId w:val="11"/></w:num>'
)
SUPPLY_STYLES = '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style>'
SUPPLY_TEXT = (
    "**SUPPLY AGREEMENT**\n\n#. **Price.** The price is Rs. 6,00,000.\n\n##. Payment within 30 days.\n\n"
    "(a) first item\n\n| Item | Price |\n|---|---|\n| Steel | 100 \\| 200 |"
)

V1 = (
    "**SERVICES AGREEMENT**\n\n#. **Services.** The provider shall clean the office.\n\n"
    "##. Cleaning happens every day.\n\n#. **Fees.** The fee is Rs. 10,000 a month.\n\n"
    "| Service | Fee |\n|---|---|\n| Cleaning | 10,000 |"
)
V2 = (
    "**SERVICES AGREEMENT**\n\n#. **Services.** The provider shall clean and guard the office.\n\n"
    "##. Cleaning happens every day.\n\n#. **Term.** One year from [start date].\n\n"
    "#. **Fees.** The fee is Rs. 12,000 a month.\n\n"
    "| Service | Fee |\n|---|---|\n| Cleaning | 12,000 |\n| Security | 5,000 |"
)


def parts(data: bytes) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        out = {n: z.read(n).decode() for n in z.namelist() if n.endswith(".xml") or n.endswith(".rels")}
    for xml in out.values():
        ET.fromstring(xml)  # noqa: S314 - our own export: every part must be well-formed XML
    return out


# --------------------------------------------------------------------------- markup (C3)


def test_markup_numbers_clauses_and_reads_tables() -> None:
    blocks = markup.parse(
        "#. First\n##. Sub one\n##. Sub **two** here\n###. Deep\n#. Second\n"
        "\n| A | B |\n|---|---|\n| 1 | x \\| y |\nplain **bold** and ** loose"
    )
    paras = [b for b in blocks if isinstance(b, markup.Para)]
    assert [p.number for p in paras[:5]] == ["1.", "1.1", "1.2", "1.2.1", "2."]
    assert paras[2].spans == [markup.Span("Sub "), markup.Span("two", True), markup.Span(" here")]
    table = next(b for b in blocks if isinstance(b, markup.Table))
    assert table.header and [[markup.span_text(c) for c in row] for row in table.rows] == [
        ["A", "B"],
        ["1", "x | y"],
    ]
    assert paras[-1].spans[1] == markup.Span("bold", True) and paras[-1].spans[-1].text.endswith("** loose")
    assert markup.parse("##. Orphan")[0].number == "1.1"  # type: ignore[union-attr]
    assert markup.to_plain("#. **Term.** One year\n\n| a | b |") == "1. Term. One year\n\na\tb"


# --------------------------------------------------------------------------- contracts as drafts (A1)


async def test_contracts_are_drafts_with_templates_type_and_value(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    mid = await team(client, world, new_matter)
    h = world.associate_a.headers
    templates = (await client.get("/v1/drafts/templates", headers=h)).json()
    assert {"nda", "services", "leave-licence"} <= {t["key"] for t in templates}

    d = await create(client, mid, h, kind="contract", title="Plain contract", content="#. One")
    assert d["kind"] == "contract"  # the gap's probe: kind=contract used to be refused with 422

    d = await create(client, mid, h, template="nda", contract_value="250000")
    assert d["kind"] == "contract" and d["template"] == "nda" and d["contract_type"] == "NDA"
    assert d["contract_value"] == 250000 and d["title"] == "Non-disclosure agreement (mutual)"
    assert "#. **Purpose**" in d["content"] and d["versions"][0]["note"].startswith(
        "Created from the template"
    )
    assert (
        await client.post(f"/v1/matters/{mid}/drafts", json={"template": "nope"}, headers=h)
    ).status_code == 422

    r = await client.patch(
        f"/v1/drafts/{d['id']}", json={"contract_type": "Services", "contract_value": None}, headers=h
    )
    assert (
        r.status_code == 200
        and r.json()["contract_type"] == "Services"
        and r.json()["contract_value"] is None
    )
    listed = (await client.get(f"/v1/matters/{mid}/drafts", headers=h)).json()
    assert next(x for x in listed if x["id"] == d["id"])["contract_type"] == "Services"


async def test_a_studio_document_goes_into_a_matter_as_a_draft(
    client: AsyncClient, world: World, new_matter: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    mid = await team(client, world, new_matter)
    studio_ids = {}
    async with owner_engine.begin() as conn:
        for key, status in (("done", "complete"), ("busy", "streaming")):
            sid = uuid.uuid4()
            await conn.execute(
                text(
                    "INSERT INTO studio_documents (id, firm_id, template, title, content, status, created_by, owner_id) "
                    "VALUES (:id, :f, 'service_agreement', :t, :c, :s, :u, :u)"
                ),
                {
                    "id": sid,
                    "f": world.firm_a,
                    "t": f"Cleaning services ({key})",
                    "c": "SERVICE AGREEMENT\n\n1. Services. The provider cleans the office.",
                    "s": status,
                    "u": world.associate_a.id,
                },
            )
            studio_ids[key] = sid
    h = world.associate_a.headers
    url = f"/v1/matters/{mid}/drafts/from-studio"
    r = await client.post(url, json={"studio_document_id": str(studio_ids["done"])}, headers=h)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["kind"] == "contract" and d["title"] == "Cleaning services (done)" and d["contract_type"]
    assert d["content"].startswith("SERVICE AGREEMENT") and d["origin"]["type"] == "studio"
    assert d["versions"][0]["note"] == "Created from the drafting studio"
    r = await client.post(url, json={"studio_document_id": str(studio_ids["busy"])}, headers=h)
    assert r.status_code == 422  # not finished yet
    r = await client.post(url, json={"studio_document_id": str(uuid.uuid4())}, headers=h)
    assert r.status_code == 404
    viewer = world.paralegal_a.headers  # a viewer on the matter cannot create drafts in it
    assert (
        await client.post(url, json={"studio_document_id": str(studio_ids["done"])}, headers=viewer)
    ).status_code == 403


# --------------------------------------------------------------------------- Word in and out (C2, C3)


async def test_a_word_file_opens_as_an_editable_draft(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    mid = await team(client, world, new_matter)
    h = world.associate_a.headers
    data = word(SUPPLY_BODY, numbering=SUPPLY_NUMBERING, styles=SUPPLY_STYLES, comments=1)
    r = await client.post(
        f"/v1/matters/{mid}/drafts/import",
        files={"file": ("Zenith supply.docx", data, "application/octet-stream")},
        headers=h,
    )
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["content"] == SUPPLY_TEXT and d["kind"] == "contract" and d["title"] == "Zenith supply"
    note = d["versions"][0]["note"]
    assert "2 tracked changes in the file accepted" in note and "1 Word comment not imported" in note
    assert d["origin"] == {
        "type": "word",
        "filename": "Zenith supply.docx",
        "document_id": None,
        "tracked_changes": 2,
        "comments": 1,
    }

    # a Word file already in the matter's documents
    up = await upload(
        client, mid, h, ("lease.docx", word("<w:p><w:r><w:t>Lease of shop 4</w:t></w:r></w:p>"))
    )
    await run_jobs()
    doc_id = up["files"][0]["document_id"]
    r = await client.post(
        f"/v1/matters/{mid}/drafts/import", data={"document_id": doc_id, "kind": "other"}, headers=h
    )
    assert r.status_code == 201, r.text
    assert r.json()["content"] == "Lease of shop 4" and r.json()["kind"] == "other"

    # not Word, or someone else's
    bad = await client.post(
        f"/v1/matters/{mid}/drafts/import",
        files={"file": ("x.docx", b"not a zip", "application/octet-stream")},
        headers=h,
    )
    assert bad.status_code == 422
    other = await client.post("/v1/matters", json={"title": "Other matter", "client_name": "X"}, headers=h)
    r = await client.post(
        f"/v1/matters/{other.json()['id']}/drafts/import", data={"document_id": doc_id}, headers=h
    )
    assert r.status_code == 404


async def test_word_export_shows_changes_as_tracked_changes_and_comes_back_as_a_version(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    mid = await team(client, world, new_matter)
    h = world.associate_a.headers
    d = await create(client, mid, h, kind="contract", title="Office services", content=V1)
    assert (await save(client, d["id"], h, V2, 1)).status_code == 201

    plain = await client.get(f"/v1/drafts/{d['id']}/export", headers=h)
    xml = parts(plain.content)
    doc = xml["word/document.xml"]
    assert "<w:ins " not in doc and "<w:trackRevisions/>" not in xml["word/settings.xml"]
    assert '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>' in doc  # Word numbers the clauses
    assert '<w:ilvl w:val="1"/>' in doc and "%1.%2" in xml["word/numbering.xml"]
    assert "<w:tbl>" in doc and "<w:tblHeader/>" in doc and "<w:b/>" in doc and "**" not in doc
    assert '<w:highlight w:val="yellow"/>' in doc  # [placeholders]

    r = await client.get(f"/v1/drafts/{d['id']}/export", params={"version": 2, "changes_since": 1}, headers=h)
    assert r.status_code == 200
    assert "changes%20since%20v1" in r.headers["content-disposition"]
    xml = parts(r.content)
    doc = xml["word/document.xml"]
    assert "<w:trackRevisions/>" in xml["word/settings.xml"]
    assert "Changes since version 1 are shown as tracked changes." in doc
    assert re.search(
        r'<w:ins [^>]*><w:r><w:t xml:space="preserve">[^<]*and guard[^<]*</w:t>', doc
    )  # new words
    assert '<w:delText xml:space="preserve">10,000</w:delText>' in doc  # deleted figure
    assert 'w:author="associate"' in doc
    assert "<w:rPr><w:ins " in doc  # the whole new clause "Term" is an inserted paragraph
    assert "<w:trPr><w:ins " in doc  # the new table row
    bad = await client.get(
        f"/v1/drafts/{d['id']}/export", params={"version": 1, "changes_since": 2}, headers=h
    )
    assert bad.status_code == 422

    # Sent back as it is: importing it gives exactly version 2 (the export's own stamp and notes are left out)
    r = await client.post(
        f"/v1/drafts/{d['id']}/import",
        files={"file": ("Office services v2.docx", r.content, "application/octet-stream")},
        headers=h,
    )
    assert r.status_code == 422 and "same text as version 2" in r.json()["detail"]
    # The other side edits it in Word with tracking on: their changes come in as the next version
    theirs = word(
        '<w:p><w:r><w:t xml:space="preserve">The fee is Rs. </w:t></w:r>'
        '<w:del w:id="9" w:author="Zenith"><w:r><w:delText>12,000</w:delText></w:r></w:del>'
        '<w:ins w:id="10" w:author="Zenith"><w:r><w:t>11,000</w:t></w:r></w:ins></w:p>'
    )
    r = await client.post(
        f"/v1/drafts/{d['id']}/import",
        files={"file": ("from Zenith.docx", theirs, "application/octet-stream")},
        headers=h,
    )
    assert r.status_code == 201 and r.json()["version_no"] == 3, r.text
    assert r.json()["note"].startswith("Imported from from Zenith.docx (2 tracked changes")
    full = await get(client, d["id"], h)
    assert full["content"] == "The fee is Rs. 11,000" and "draft.import" in {
        a["action"] for a in full["activity"]
    }


# --------------------------------------------------------------------------- several approvers and rules (C6)


async def test_several_approvers_all_or_any(
    client: AsyncClient, world: World, new_matter: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    mid = await team(client, world, new_matter)
    p2 = await second_partner(owner_engine, world, client, mid)
    author, lead = world.associate_a.headers, world.partner_a.headers
    both = [str(world.partner_a.id), str(p2.id)]

    d = await create(client, mid, author, title="Board note", content="text")
    r = await client.post(
        f"/v1/drafts/{d['id']}/review",
        json={"reviewer_ids": both, "mode": "all", "message": "Both, please"},
        headers=author,
    )
    assert r.status_code == 200, r.text
    review = r.json()["reviews"][0]
    assert review["mode"] == "all" and {a["user"]["id"] for a in review["approvers"]} == set(both)
    assert {p["id"] for p in r.json()["approvers"]} == set(both)
    for u in (world.partner_a, p2):  # each is asked, in the app and in their list
        assert [n["kind"] for n in await notes(client, u, d["id"])] == ["draft.review_requested"]
        assert d["id"] in {
            x["id"] for x in (await client.get("/v1/drafts/awaiting-me", headers=u.headers)).json()
        }
        waiting = (await client.get("/v1/notifications/approvals", headers=u.headers)).json()
        mine = next(w for w in waiting if w["id"] == d["id"])
        assert mine["subject"] == "draft" and mine["message"] == "Both, please" and mine["version_no"] == 1
        assert mine["link"] == f"/matters/{mid}/drafts/{d['id']}"

    r = await client.post(f"/v1/drafts/{d['id']}/review/decision", json={"decision": "approve"}, headers=lead)
    assert r.json()["status"] == "in_review"  # one of two
    assert [a["status"] for a in r.json()["reviews"][0]["approvers"] if a["user"]["id"] == both[0]] == [
        "approved"
    ]
    again = await client.post(
        f"/v1/drafts/{d['id']}/review/decision", json={"decision": "approve"}, headers=lead
    )
    assert again.status_code == 409
    assert d["id"] not in {x["id"] for x in (await client.get("/v1/drafts/awaiting-me", headers=lead)).json()}
    r = await client.post(
        f"/v1/drafts/{d['id']}/review/decision", json={"decision": "approve"}, headers=p2.headers
    )
    assert r.json()["status"] == "approved" and r.json()["approved_by"]["id"] == str(p2.id)
    assert [n["kind"] for n in await notes(client, world.associate_a, d["id"])] == ["draft.approved"]

    # "any": one approval is enough, the other approver is no longer needed
    d2 = await create(client, mid, author, title="Letter", content="text")
    await client.post(
        f"/v1/drafts/{d2['id']}/review", json={"reviewer_ids": both, "mode": "any"}, headers=author
    )
    r = await client.post(
        f"/v1/drafts/{d2['id']}/review/decision", json={"decision": "approve"}, headers=p2.headers
    )
    assert r.json()["status"] == "approved"
    statuses = {a["user"]["id"]: a["status"] for a in r.json()["reviews"][0]["approvers"]}
    assert statuses == {str(p2.id): "approved", str(world.partner_a.id): "not_needed"}

    # one request for changes ends the request, whatever the mode
    d3 = await create(client, mid, author, title="Reply", content="text")
    await client.post(
        f"/v1/drafts/{d3['id']}/review", json={"reviewer_ids": both, "mode": "all"}, headers=author
    )
    r = await client.post(
        f"/v1/drafts/{d3['id']}/review/decision",
        json={"decision": "request_changes", "note": "Add the cure period"},
        headers=lead,
    )
    assert r.json()["status"] == "changes_requested" and r.json()["can_edit"] is True
    assert [n["kind"] for n in await notes(client, world.associate_a, d3["id"])] == [
        "draft.changes_requested"
    ]
    blocked = await client.post(
        f"/v1/drafts/{d3['id']}/review/decision", json={"decision": "approve"}, headers=p2.headers
    )
    assert blocked.status_code == 409

    # withdrawing tells the approvers who had not decided
    d4 = await create(client, mid, author, title="Memo", content="text")
    await client.post(f"/v1/drafts/{d4['id']}/review", json={"reviewer_ids": both}, headers=author)
    r = await client.post(f"/v1/drafts/{d4['id']}/review/withdraw", headers=author)
    assert r.json()["status"] == "draft"
    assert [n["kind"] for n in await notes(client, p2, d4["id"])] == [
        "draft.review_withdrawn",
        "draft.review_requested",
    ]


async def test_paralegals_never_approve(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    mid = str(new_matter["id"])
    lead = world.partner_a.headers
    r = await client.post(
        f"/v1/matters/{mid}/members",
        json={"user_id": str(world.associate_a.id), "matter_role": "member"},
        headers=lead,
    )
    assert r.status_code == 201, r.text
    # Even a paralegal made a partner on the matter (if the matter screen allows it) is never an approver
    made = await client.post(
        f"/v1/matters/{mid}/members",
        json={"user_id": str(world.paralegal_a.id), "matter_role": "partner"},
        headers=lead,
    )
    d = await create(client, mid, world.associate_a.headers, content="text")
    r = await client.post(
        f"/v1/drafts/{d['id']}/review",
        json={"reviewer_ids": [str(world.paralegal_a.id)]},
        headers=world.associate_a.headers,
    )
    assert r.status_code == 422
    if made.status_code == 201:
        assert "paralegal" in r.json()["detail"]


async def test_firm_rules_add_approvers_by_contract_type_and_value(
    client: AsyncClient, world: World, new_matter: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    mid = await team(client, world, new_matter)
    p2 = await second_partner(owner_engine, world, client, mid)
    author, lead = world.associate_a.headers, world.partner_a.headers
    kind = f"Lease-{uuid.uuid4().hex[:6]}"  # rules are firm-wide; a type of its own keeps this test apart
    rule = {
        "name": "Big leases",
        "contract_type": kind,
        "min_value": "1000000",
        "approver_roles": ["partner"],
        "mode": "all",
    }
    assert (
        await client.post("/v1/approval-rules", json=rule, headers=author)
    ).status_code == 403  # associates
    bad = {**rule, "approver_roles": [], "approver_ids": [str(world.paralegal_a.id)]}
    assert (await client.post("/v1/approval-rules", json=bad, headers=lead)).status_code == 422
    r = await client.post("/v1/approval-rules", json=rule, headers=lead)
    assert r.status_code == 201, r.text
    rule_id = r.json()["id"]
    assert rule_id in {x["id"] for x in (await client.get("/v1/approval-rules", headers=author)).json()}

    small = await create(
        client, mid, author, kind="contract", contract_type=kind.lower(), contract_value="5000", content="x"
    )
    req = (await client.get(f"/v1/drafts/{small['id']}/review/required", headers=author)).json()
    assert req["groups"] == []  # under the threshold
    r = await client.post(f"/v1/drafts/{small['id']}/review", json={}, headers=author)
    assert r.status_code == 422 and r.json()["detail"] == "Choose who should approve this draft"

    big = await create(
        client, mid, author, kind="contract", contract_type=kind, contract_value="2500000", content="x"
    )
    req = (await client.get(f"/v1/drafts/{big['id']}/review/required", headers=author)).json()
    assert [g["key"] for g in req["groups"]] == [rule_id] and req["problems"] == []
    assert {p["id"] for p in req["people"][rule_id]} == {
        str(p2.id)
    }  # partners on the matter (the lead is "lead")
    r = await client.post(
        f"/v1/drafts/{big['id']}/review", json={"reviewer_ids": [str(world.partner_a.id)]}, headers=author
    )
    assert r.status_code == 200, r.text
    groups = r.json()["reviews"][0]["groups"]
    assert [(g["key"], g["mode"]) for g in groups] == [("chosen", "any"), (rule_id, "all")]
    r = await client.post(
        f"/v1/drafts/{big['id']}/review/decision", json={"decision": "approve"}, headers=lead
    )
    assert r.json()["status"] == "in_review"  # the rule's partner must still approve
    r = await client.post(
        f"/v1/drafts/{big['id']}/review/decision", json={"decision": "approve"}, headers=p2.headers
    )
    assert r.json()["status"] == "approved"

    # a value not given counts as reaching the threshold; a named approver off the matter cannot be met
    outsider = await _user(owner_engine, world.firm_a, "partner", f"off-{uuid.uuid4().hex[:6]}@sharma.in")
    r = await client.put(
        f"/v1/approval-rules/{rule_id}", json={**rule, "approver_ids": [str(outsider.id)]}, headers=lead
    )
    assert r.status_code == 200, r.text
    unknown = await create(client, mid, author, kind="contract", contract_type=kind, content="x")
    req = (await client.get(f"/v1/drafts/{unknown['id']}/review/required", headers=author)).json()
    assert len(req["problems"]) == 1 and "not the matter lead or a partner" in req["problems"][0]
    r = await client.post(
        f"/v1/drafts/{unknown['id']}/review", json={"reviewer_ids": [str(world.partner_a.id)]}, headers=author
    )
    assert r.status_code == 422 and "Big leases" in r.json()["detail"]
    # a rule that names only the person asking is never skipped silently
    r = await client.put(
        f"/v1/approval-rules/{rule_id}",
        json={**rule, "approver_roles": [], "approver_ids": [str(world.partner_a.id)], "mode": "any"},
        headers=lead,
    )
    assert r.status_code == 200, r.text
    own = await create(client, mid, lead, kind="contract", contract_type=kind, content="x")
    req = (await client.get(f"/v1/drafts/{own['id']}/review/required", headers=lead)).json()
    assert req["groups"] == [] and "nobody else" in req["problems"][0]
    assert (await client.delete(f"/v1/approval-rules/{rule_id}", headers=lead)).status_code == 204


# --------------------------------------------------------------------------- comments, replies, mentions (C5)


async def test_replies_mentions_and_notifications(
    client: AsyncClient, world: World, new_matter: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    mid = await team(client, world, new_matter)
    d = await create(client, mid, world.associate_a.headers, title="Notice to Lotus", content="Para 1.")
    did = d["id"]
    monkeypatch.setattr(get_settings(), "mail_backend", "fake")
    monkeypatch.setattr(get_settings(), "app_url", "https://dataviv.example/ui")
    mail.OUTBOX.clear()

    r = await client.post(
        f"/v1/drafts/{did}/comments",
        json={"body": "@partner please look at para 1"},
        headers=world.paralegal_a.headers,
    )
    assert r.status_code == 201, r.text
    top = r.json()["comments"][0]
    assert [m["id"] for m in top["mentions"]] == [str(world.partner_a.id)] and top["external"] is False
    await mailer.flush()
    lead_notes = await notes(client, world.partner_a, did)
    assert [n["kind"] for n in lead_notes] == ["draft.mention"]
    assert lead_notes[0]["title"] == "paralegal mentioned you on “Notice to Lotus”"
    assert [n["kind"] for n in await notes(client, world.associate_a, did)] == ["draft.comment"]  # the author
    sent = {m.to: m for m in mail.OUTBOX}
    assert sent[world.partner_a.email].subject == "paralegal mentioned you on “Notice to Lotus”"
    assert f"https://dataviv.example/ui/#/matters/{mid}/drafts/{did}" in sent[world.partner_a.email].text
    assert sent[world.associate_a.email].subject == "paralegal commented on “Notice to Lotus”"

    r = await client.post(
        f"/v1/drafts/{did}/comments",
        json={"body": "Done.", "parent_id": top["id"]},
        headers=world.associate_a.headers,
    )
    reply = next(c for c in r.json()["comments"] if c["body"] == "Done.")
    assert reply["parent_id"] == top["id"]
    # a reply to a reply joins the same thread
    r = await client.post(
        f"/v1/drafts/{did}/comments",
        json={"body": "Thanks", "parent_id": reply["id"]},
        headers=world.paralegal_a.headers,
    )
    assert next(c for c in r.json()["comments"] if c["body"] == "Thanks")["parent_id"] == top["id"]
    assert [n["kind"] for n in await notes(client, world.paralegal_a, did)] == ["draft.comment_reply"]
    assert [n["kind"] for n in await notes(client, world.associate_a, did)] == [
        "draft.comment_reply",
        "draft.comment",
    ]

    # read one, then all; unread first
    count = (await client.get("/v1/notifications/unread-count", headers=world.associate_a.headers)).json()[
        "unread"
    ]
    first = (await notes(client, world.associate_a, did))[0]
    r = await client.post(f"/v1/notifications/{first['id']}/read", headers=world.associate_a.headers)
    assert r.status_code == 200 and r.json()["read_at"]
    after = (await client.get("/v1/notifications/unread-count", headers=world.associate_a.headers)).json()[
        "unread"
    ]
    assert after == count - 1
    assert (await notes(client, world.associate_a, did))[-1]["id"] == first["id"]  # read ones go last
    assert (
        await client.post(f"/v1/notifications/{first['id']}/read", headers=world.partner_a.headers)
    ).status_code == 404
    r = await client.post("/v1/notifications/read-all", headers=world.associate_a.headers)
    assert r.json() == {"unread": 0}
    await mailer.flush()  # the replies' e-mails, before the mail settings change back


async def test_notification_emails_wait_for_the_sweep_when_sending_fails(
    client: AsyncClient, world: World, new_matter: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    mid = await team(client, world, new_matter)
    d = await create(client, mid, world.associate_a.headers, title="Retry me", content="x")
    monkeypatch.setattr(get_settings(), "mail_backend", "fake")
    await mailer.flush()
    await mailer.sweep()  # nothing left over from other tests
    calls = {"n": 0}

    async def flaky(m: mail.Mail) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise mail.MailError("SMTPServerDisconnected: try later")
        mail.OUTBOX.append(m)

    monkeypatch.setattr(mail, "send", flaky)
    mail.OUTBOX.clear()
    await client.post(
        f"/v1/drafts/{d['id']}/comments", json={"body": "First"}, headers=world.partner_a.headers
    )
    await mailer.flush()
    assert mail.OUTBOX == []  # the first try failed; the row waits for the worker
    assert await mailer.sweep() >= 1
    assert [m.subject for m in mail.OUTBOX if m.to == world.associate_a.email] == [
        "partner commented on “Retry me”"
    ]
    monkeypatch.setattr(get_settings(), "mail_backend", "none")
    assert await mailer.sweep() == 0


async def test_workflow_approvals_are_notified(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    from tests.test_workflows_api import get_run, playbook, setup, start

    mid, docs = await setup(client, world, new_matter, run_jobs)
    book = await playbook(client, world)
    h = world.associate_a.headers
    r = await start(client, mid, h, "contract-review", agreement=docs["spa.txt"], playbook=book["id"])
    rid = r.json()["id"]
    await run_jobs()
    run = await get_run(client, rid, h)
    approval = run["approvals"][0]
    lead_notes = await notes(client, world.partner_a, rid)
    assert [n["kind"] for n in lead_notes] == ["workflow.approval_requested"]
    assert await notes(client, world.associate_a, rid) == []  # the person who started it cannot approve
    waiting = (await client.get("/v1/notifications/approvals", headers=world.partner_a.headers)).json()
    assert approval["id"] in {w["id"] for w in waiting if w["subject"] == "workflow"}
    r = await client.post(
        f"/v1/approvals/{approval['id']}/decision",
        json={"decision": "approve", "comment": "Fine"},
        headers=world.partner_a.headers,
    )
    assert r.status_code == 200
    assert [n["kind"] for n in await notes(client, world.associate_a, rid)] == ["workflow.approved"]


# --------------------------------------------------------------------------- guest links (C4)


async def guest(client: AsyncClient, token: str) -> Any:
    return await client.get("/v1/guest", headers={"X-Guest-Token": token})


async def test_people_outside_the_firm_read_and_comment_through_a_guest_link(
    client: AsyncClient, world: World, new_matter: dict[str, Any]
) -> None:
    guests.reset_limits()
    mid = await team(client, world, new_matter)
    h = world.associate_a.headers
    d = await create(client, mid, h, kind="contract", title="Supply agreement", content="#. Price is Rs. 5")
    did = d["id"]
    await client.post(f"/v1/drafts/{did}/comments", json={"body": "Internal: can we go lower?"}, headers=h)
    soon = (date.today() + timedelta(days=7)).isoformat()
    url = f"/v1/drafts/{did}/guest-links"
    too_long = (date.today() + timedelta(days=31)).isoformat()
    past = (date.today() - timedelta(days=2)).isoformat()
    for when in (too_long, past):
        assert (
            await client.post(url, json={"label": "Zenith", "expires_on": when}, headers=h)
        ).status_code == 422
    assert (await client.post(url, json={"label": "Zenith"}, headers=h)).status_code == 422  # expiry required
    viewer = world.paralegal_a.headers
    assert (
        await client.post(url, json={"label": "Zenith", "expires_on": soon}, headers=viewer)
    ).status_code == 403

    r = await client.post(url, json={"label": "Zenith (their counsel)", "expires_on": soon}, headers=h)
    assert r.status_code == 201, r.text
    read_only = r.json()["token"]
    assert r.json()["path"] == f"/guest/{read_only}" and r.json()["link"]["version_no"] == 1
    r = await client.post(
        url, json={"label": "Zenith (their counsel)", "expires_on": soon, "can_comment": True}, headers=h
    )
    token, link_id = r.json()["token"], r.json()["link"]["id"]

    v = await guest(client, read_only)
    assert v.status_code == 200, v.text
    view = v.json()
    assert view["content"] == "#. Price is Rs. 5" and view["firm_name"] == "Sharma & Associates"
    assert view["comments"] == [] and view["can_comment"] is False  # internal comments are never shown
    r = await client.post(
        "/v1/guest/comments", json={"name": "Ravi", "body": "Too high"}, headers={"X-Guest-Token": read_only}
    )
    assert r.status_code == 403

    # a later version is not shared until a lawyer says so
    await save(client, did, h, "#. Price is Rs. 4", 1)
    assert (await guest(client, token)).json()["content"] == "#. Price is Rs. 5"
    r = await client.post(
        "/v1/guest/comments",
        json={"name": "Ravi Kumar", "body": "Can the price be Rs. 3?", "quote": "Rs. 5"},
        headers={"X-Guest-Token": token},
    )
    assert r.status_code == 201, r.text
    theirs = r.json()["comments"][0]
    assert theirs["author_name"] == "Ravi Kumar" and theirs["from_firm"] is False

    full = await get(client, did, h)
    ext = next(c for c in full["comments"] if c["external"])
    assert (
        ext["author"] is None
        and ext["guest_name"] == "Ravi Kumar"
        and ext["guest_link_label"] == "Zenith (their counsel)"
    )
    assert [n["kind"] for n in await notes(client, world.associate_a, did)] == ["draft.guest_comment"]
    await client.post(
        f"/v1/drafts/{did}/comments", json={"body": "We can do Rs. 4.", "parent_id": ext["id"]}, headers=h
    )
    view = (await guest(client, token)).json()
    assert [(c["body"], c["from_firm"]) for c in view["comments"]] == [
        ("Can the price be Rs. 3?", False),
        ("We can do Rs. 4.", True),
    ]
    assert view["comments"][1]["author_name"] == "associate (Sharma & Associates)"
    r = await client.post(
        "/v1/guest/comments",
        json={"name": "Ravi Kumar", "body": "Agreed", "parent_id": view["comments"][1]["id"]},
        headers={"X-Guest-Token": token},
    )
    assert r.json()["comments"][-1]["parent_id"] == theirs["id"]
    internal = next(c for c in full["comments"] if not c["external"])
    r = await client.post(
        "/v1/guest/comments",
        json={"name": "Ravi", "body": "x", "parent_id": internal["id"]},
        headers={"X-Guest-Token": token},
    )
    assert r.status_code == 404  # a guest cannot reach the firm's internal threads

    r = await client.post(f"{url}/{link_id}/share-latest", headers=h)
    assert next(lk for lk in r.json()["guest_links"] if lk["id"] == link_id)["version_no"] == 2
    assert (await guest(client, token)).json()["content"] == "#. Price is Rs. 4"
    detail = await client.get(f"/v1/drafts/{did}", headers=world.partner_b.headers)
    assert detail.status_code == 404  # other firms see nothing
    r = await client.post(f"{url}/{link_id}/revoke", headers=h)
    link = next(lk for lk in r.json()["guest_links"] if lk["id"] == link_id)
    assert (
        link["active"] is False
        and link["revoked_by"]["id"] == str(world.associate_a.id)
        and link["views"] >= 3
    )
    gone = await guest(client, token)
    assert gone.status_code == 404 and "expired or been withdrawn" in gone.json()["detail"]
    assert (await guest(client, "made-up-token")).status_code == 404
    actions = {a["action"] for a in (await get(client, did, h))["activity"]}
    assert {
        "draft.guest_link_created",
        "draft.guest_view",
        "draft.guest_comment",
        "draft.guest_link_revoked",
    } <= actions


async def test_guest_links_are_rate_limited_and_expire(
    client: AsyncClient,
    world: World,
    new_matter: dict[str, Any],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    guests.reset_limits()
    mid = await team(client, world, new_matter)
    h = world.associate_a.headers
    d = await create(client, mid, h, content="text")
    soon = (date.today() + timedelta(days=1)).isoformat()
    r = await client.post(
        f"/v1/drafts/{d['id']}/guest-links",
        json={"label": "Client", "expires_on": soon, "can_comment": True},
        headers=h,
    )
    token, link_id = r.json()["token"], r.json()["link"]["id"]
    monkeypatch.setattr(guests, "COMMENT_LIMIT", (2, 600.0))
    for _ in range(2):
        r = await client.post(
            "/v1/guest/comments", json={"name": "A", "body": "b"}, headers={"X-Guest-Token": token}
        )
        assert r.status_code == 201
    r = await client.post(
        "/v1/guest/comments", json={"name": "A", "body": "b"}, headers={"X-Guest-Token": token}
    )
    assert r.status_code == 429
    async with owner_engine.begin() as conn:  # the expiry passes
        await conn.execute(
            text("UPDATE draft_guest_links SET expires_at = now() - interval '1 minute' WHERE id = :i"),
            {"i": link_id},
        )
    assert (await guest(client, token)).status_code == 404
    guests.reset_limits()
