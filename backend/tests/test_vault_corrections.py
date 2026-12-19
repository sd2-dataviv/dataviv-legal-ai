"""Correcting a document's type (gap B8) and reading scans again once OCR is set up (gap C11)."""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import get_settings
from app.modules.vault import pipeline
from app.modules.vault.ocr import OcrPage
from tests.conftest import World, _user
from tests.factories import make_pdf
from tests.test_vault_api import upload

RunJobs = Callable[[], Awaitable[int]]

# A settlement agreement whose recitals mention an order: the rules read it as an agreement now, and a person
# can still correct a document the rules get wrong.
MOU = (
    b"COURT NOTE\n\nIN THE HIGH COURT OF DELHI\nORDER dated 01.02.2026 noted by the parties.\n\n"
    b"The parties record their understanding on the matters below."
)
SCAN = make_pdf([[], []])  # two pages with no text layer


async def docs_by_title(client: AsyncClient, mid: str, h: dict[str, str]) -> dict[str, Any]:
    return {d["title"]: d for d in (await client.get(f"/v1/matters/{mid}/documents", headers=h)).json()}


async def test_a_person_corrects_the_type_and_reading_again_keeps_it(
    client: AsyncClient,
    world: World,
    new_matter: dict[str, Any],
    run_jobs: RunJobs,
    owner_engine: AsyncEngine,
) -> None:
    mid, h = str(new_matter["id"]), world.partner_a.headers
    await upload(client, mid, h, ("mou.txt", MOU))
    await run_jobs()
    doc = (await docs_by_title(client, mid, h))["mou.txt"]
    assert doc["doc_type"] == "order" and doc["doc_type_source"] == "auto"
    url = f"/v1/documents/{doc['id']}"

    r = await client.put(f"{url}/type", json={"doc_type": "agreement"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["doc_type"] == "agreement" and r.json()["doc_type_source"] == "manual"
    assert r.json()["doc_type_set_at"]
    assert (await client.put(f"{url}/type", json={"doc_type": "poem"}, headers=h)).status_code == 422

    # Viewers cannot change it; people outside the matter do not see it
    viewer = await _user(owner_engine, world.firm_a, "associate", f"v-{uuid.uuid4().hex[:6]}@sharma.in")
    r = await client.post(
        f"/v1/matters/{mid}/members", json={"user_id": str(viewer.id), "matter_role": "viewer"}, headers=h
    )
    assert r.status_code == 201
    assert (
        await client.put(f"{url}/type", json={"doc_type": "order"}, headers=viewer.headers)
    ).status_code == 403
    r = await client.put(f"{url}/type", json={"doc_type": "order"}, headers=world.paralegal_a.headers)
    assert r.status_code == 404

    # Reading it again (or a new version) does not undo the correction; search by type finds it
    r = await client.post(f"{url}/reprocess", headers=h)
    assert r.status_code == 202, r.text
    await run_jobs()
    doc = (await client.get(url, headers=h)).json()
    assert doc["doc_type"] == "agreement" and doc["status"] == "indexed"
    await upload(client, mid, h, ("mou.txt", MOU + b"\nSigned at Delhi."))
    await run_jobs()
    assert (await client.get(url, headers=h)).json()["doc_type"] == "agreement"
    r = await client.post(
        "/v1/search",
        json={"query": "understanding", "matter_ids": [mid], "doc_types": ["agreement"]},
        headers=h,
    )
    assert doc["id"] in {x["document_id"] for x in r.json()["hits"]}

    async with owner_engine.connect() as conn:
        detail = await conn.scalar(
            text("SELECT detail FROM audit_events WHERE action = 'document.type_set' AND object_id = :d"),
            {"d": doc["id"]},
        )
    assert detail == {"from": "order", "to": "agreement"}


async def test_a_scan_says_ocr_is_missing_and_can_be_read_again(
    client: AsyncClient,
    world: World,
    new_matter: dict[str, Any],
    run_jobs: RunJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mid, h = str(new_matter["id"]), world.partner_a.headers
    await upload(client, mid, h, ("scan.pdf", SCAN))
    await run_jobs()
    doc = (await docs_by_title(client, mid, h))["scan.pdf"]
    assert doc["status"] == "partial" and doc["ocr_pending_pages"] == [1, 2]
    assert doc["error"] == "This looks like a scan. Text could not be read because OCR is not set up."
    assert doc["ocr_ready"] is False

    # OCR is set up: the document panel can read it again
    class FakeOcr:
        async def recognise(self, data: bytes, filename: str, mime: str) -> list[OcrPage]:
            return [
                OcrPage(1, "LEASE DEED\nThis Lease Deed is made between A and B.", 0.91),
                OcrPage(2, "The monthly rent is fifty thousand rupees.", 0.88),
            ]

    monkeypatch.setattr(get_settings(), "ocr_url", "http://ocr.test")
    monkeypatch.setattr(pipeline, "get_ocr_client", lambda: FakeOcr())
    url = f"/v1/documents/{doc['id']}"
    assert (await client.get(url, headers=h)).json()["ocr_ready"] is True
    r = await client.post(f"{url}/reprocess", headers=h)
    assert r.status_code == 202
    assert (await client.post(f"{url}/reprocess", headers=h)).status_code == 409  # already queued
    await run_jobs()
    doc = (await client.get(url, headers=h)).json()
    assert doc["status"] == "indexed" and doc["ocr_pending_pages"] == [] and doc["error"] is None
    assert doc["doc_type"] == "agreement" and doc["chunk_count"] >= 1
