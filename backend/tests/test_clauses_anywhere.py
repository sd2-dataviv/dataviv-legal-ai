"""Clause library and playbook checks outside a matter draft (gap C8), starter playbooks for a new firm (gap C7)
and no database connection held while the model reads (gap C26)."""

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.llm import use_backend
from app.db.session import get_engine
from app.modules.clauses import check
from app.modules.clauses.starter import STARTER_PLAYBOOKS
from tests.conftest import SeedUser, World, _user, make_firm
from tests.test_studio_api import ScriptedBackend, generate, nda, share_with

CONTRACT = """MUTUAL NON-DISCLOSURE AGREEMENT
This Agreement is made at Mumbai on 1 December 2026 between Acme Pvt Ltd and Beta LLP.
1. Confidential information means all information disclosed in any form, whether or not marked confidential.
2. The confidentiality obligations last for two years after the agreement ends.
3. This Agreement is governed by the laws of India.
"""


async def new_firm(owner_engine: AsyncEngine) -> tuple[SeedUser, SeedUser]:
    firm = await make_firm(owner_engine, f"New Firm {uuid.uuid4().hex[:6]}")
    tag = uuid.uuid4().hex[:6]
    return (
        await _user(owner_engine, firm, "partner", f"partner-{tag}@new.in"),
        await _user(owner_engine, firm, "paralegal", f"paralegal-{tag}@new.in"),
    )


async def test_a_new_firm_starts_with_starter_playbooks(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    partner, paralegal = await new_firm(owner_engine)
    books = (await client.get("/v1/clauses/playbooks", headers=paralegal.headers)).json()
    assert len(books) == len(STARTER_PLAYBOOKS) == 7
    types = {b["contract_type"] for b in books}
    assert {
        "nda",
        "services agreement",
        "employment",
        "supply agreement",
        "software licence",
        "lease",
    } <= types
    assert all("review" in b["description"] and b["clauses"] >= 6 for b in books)
    # The workflow screens see the same playbooks, with full positions
    full = (await client.get("/v1/playbooks", headers=partner.headers)).json()
    nda_book = next(b for b in full if b["contract_type"] == "nda")
    assert any("Specific Relief Act, 1963" in c["preferred"] for c in nda_book["clauses"])
    # Asking again adds nothing
    assert len((await client.get("/v1/clauses/playbooks", headers=partner.headers)).json()) == 7
    # A firm that removes them is not given them again; a partner can add them back on purpose
    for b in full:
        assert (await client.delete(f"/v1/playbooks/{b['id']}", headers=partner.headers)).status_code == 204
    assert (await client.get("/v1/clauses/playbooks", headers=partner.headers)).json() == []
    assert (await client.post("/v1/clauses/starter-playbooks", headers=paralegal.headers)).status_code == 403
    r = await client.post("/v1/clauses/starter-playbooks", headers=partner.headers)
    assert r.status_code == 201 and len(r.json()) == 7
    assert (await client.post("/v1/clauses/starter-playbooks", headers=partner.headers)).status_code == 409


async def test_any_text_can_be_checked_against_a_playbook(
    client: AsyncClient, owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    partner, paralegal = await new_firm(owner_engine)
    books = (await client.get("/v1/clauses/playbooks", headers=partner.headers)).json()
    book = next(b for b in books if b["contract_type"] == "nda")

    # No database connection is checked out while the model reads (gap C26)
    held: list[int] = []
    real = check.complete_with_retry

    async def watching(*args: Any, **kwargs: Any) -> Any:
        held.append(get_engine().pool.checkedout())  # type: ignore[attr-defined]
        return await real(*args, **kwargs)

    monkeypatch.setattr(check, "complete_with_retry", watching)
    r = await client.post(
        "/v1/clauses/check",
        json={"text": CONTRACT, "playbook_id": book["id"], "side": "disclosing party", "label": "pasted NDA"},
        headers=paralegal.headers,
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert held == [0]
    assert out["draft_id"] is None and out["playbook_name"] == book["name"]
    assert len(out["clauses"]) == book["clauses"] and sum(out["counts"].values()) == book["clauses"]
    rows = {c["key"]: c for c in out["clauses"]}
    assert rows["governing_law"]["position"] == "fallback" and rows["governing_law"]["quote_found"]
    assert not out["truncated"] and out["checked_chars"] == len(CONTRACT)

    async with owner_engine.connect() as conn:
        detail = await conn.scalar(
            text("SELECT detail FROM audit_events WHERE action = 'clause.check' AND actor_id = :u"),
            {"u": paralegal.id},
        )
    assert detail["label"] == "pasted NDA" and detail["chars"] == len(CONTRACT)
    assert CONTRACT[:40] not in str(detail)  # the text itself is not kept

    r = await client.post(
        "/v1/clauses/check", json={"text": "  ", "playbook_id": book["id"]}, headers=partner.headers
    )
    assert r.status_code == 422
    r = await client.post(
        "/v1/clauses/check",
        json={"text": CONTRACT, "playbook_id": str(uuid.uuid4())},
        headers=partner.headers,
    )
    assert r.status_code == 404


async def test_a_studio_document_can_be_checked(
    client: AsyncClient, world: World, owner_engine: AsyncEngine
) -> None:
    with use_backend(ScriptedBackend()):
        doc = await generate(client, world.associate_a.headers, nda(uuid.uuid4().hex[:8]))
    books = (await client.get("/v1/clauses/playbooks", headers=world.associate_a.headers)).json()
    assert books, "a firm always has something to check against"
    body = {"text": doc["content"], "playbook_id": books[0]["id"], "studio_document_id": doc["id"]}
    r = await client.post("/v1/clauses/check", json=body, headers=world.associate_a.headers)
    assert r.status_code == 200 and r.json()["studio_document_id"] == doc["id"]
    other = await _user(owner_engine, world.firm_a, "associate", f"a-{uuid.uuid4().hex[:6]}@sharma.in")
    assert (await client.post("/v1/clauses/check", json=body, headers=other.headers)).status_code == 404
    await share_with(client, world.associate_a.headers, doc["id"], other.id, "view")
    assert (await client.post("/v1/clauses/check", json=body, headers=other.headers)).status_code == 200


async def test_the_draft_check_holds_no_connection_during_the_model_call(
    client: AsyncClient, world: World, new_matter: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    h = world.partner_a.headers
    r = await client.post(
        f"/v1/matters/{new_matter['id']}/drafts", json={"title": "NDA", "content": CONTRACT}, headers=h
    )
    assert r.status_code == 201, r.text
    d = r.json()
    book = (await client.get("/v1/clauses/playbooks", headers=h)).json()[0]
    held: list[int] = []
    real = check.complete_with_retry

    async def watching(*args: Any, **kwargs: Any) -> Any:
        held.append(get_engine().pool.checkedout())  # type: ignore[attr-defined]
        return await real(*args, **kwargs)

    monkeypatch.setattr(check, "complete_with_retry", watching)
    r = await client.post(f"/v1/drafts/{d['id']}/clause-check", json={"playbook_id": book["id"]}, headers=h)
    assert r.status_code == 200, r.text
    assert held == [0] and r.json()["draft_id"] == d["id"]
