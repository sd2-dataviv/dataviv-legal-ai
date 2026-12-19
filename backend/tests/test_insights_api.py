"""INS-01..03 and CTR-09: the contract dashboard, team efficiency, the firm overview and asking the register."""

from datetime import date, timedelta
from typing import Any

from httpx import AsyncClient

from app.modules.contracts.ask import brackets, cited, odd_dates, pick
from app.modules.contracts.dates import today
from app.modules.contracts.schemas import ContractOut
from tests.conftest import World
from tests.test_contracts_api import END, RunJobs, deadlines, scanned


async def get(client: AsyncClient, path: str, h: dict[str, str], **params: Any) -> dict[str, Any]:
    r = await client.get(path, params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


async def test_dashboard_counts_the_work_and_who_did_it(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    mid, _ = await scanned(client, world, new_matter, run_jobs)
    h = world.associate_a.headers
    first, second = (await deadlines(client, h, matter_id=mid))[:2]
    r = await client.patch(
        f"/v1/deadlines/{first['id']}",
        json={"assigned_to": str(world.associate_a.id), "confirmed": True},
        headers=h,
    )
    assert r.status_code == 200, r.text
    r = await client.patch(f"/v1/deadlines/{second['id']}", json={"status": "done"}, headers=h)
    assert r.status_code == 200, r.text

    lead = await get(client, "/v1/insights", world.partner_a.headers, days=30, matter_id=mid)
    assert (
        lead["scope"] == "matter"
        and lead["matters"] == 1
        and lead["contracts"] == 1
        and not lead["people_limited"]
    )
    assert sum(lead["by_state"].values()) == 1
    assert sum(m["contracts_ending"] for m in lead["endings"]) == 1
    assert (
        next(m for m in lead["endings"] if m["contracts_ending"])["month"] == END.replace(day=1).isoformat()
    )
    assert lead["closed"] == 1 and lead["closed_on_time"] == 1 and lead["on_time_rate"] == 1.0
    assert sum(w["closed"] for w in lead["weeks"]) == 1 and len(lead["weeks"]) == 5
    names = {p["user_id"]: p for p in lead["people"]}
    assert str(world.partner_a.id) in names and str(world.paralegal_a.id) in names
    me = names[str(world.associate_a.id)]
    assert (me["open_assigned"], me["closed"], me["closed_on_time"], me["checked"]) == (1, 1, 1, 1)

    own = await get(client, "/v1/insights", h, matter_id=mid)
    assert own["scope"] == "matter" and own["people_limited"]
    assert [p["user_id"] for p in own["people"]] == [str(world.associate_a.id)]
    assert own["closed"] == 1  # the totals are still the matter's

    # Someone else's matter is not theirs to count
    r = await client.get("/v1/insights", params={"matter_id": mid}, headers=world.partner_b.headers)
    assert r.status_code == 404
    every = await get(client, "/v1/insights", world.partner_a.headers)
    assert every["scope"] == "matters" and every["contracts"] >= 1 and every["closed"] >= 1


async def test_firm_overview_is_for_admins_and_names_nothing(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    mid, _ = await scanned(client, world, new_matter, run_jobs)
    r = await client.get("/v1/admin/insights", headers=world.partner_a.headers)
    assert r.status_code == 403
    r = await client.get("/v1/admin/insights", params={"days": 90}, headers=world.admin_a.headers)
    assert r.status_code == 200, r.text
    firm = r.json()
    assert firm["scope"] == "firm" and firm["contracts"] >= 1 and firm["open_deadlines"] >= 2
    assert str(world.associate_a.id) in {p["user_id"] for p in firm["people"]}
    text = r.text.lower()
    for secret in (new_matter["title"].lower(), "acme", "zenith", "service agreement"):
        assert secret not in text, secret
    # The admin is still not on the matter
    r = await client.get(f"/v1/matters/{mid}", headers=world.admin_a.headers)
    assert r.status_code == 404
    r = await client.get("/v1/admin/insights", headers=world.partner_b.headers)
    assert r.status_code == 403


async def test_ask_the_register(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    mid, _ = await scanned(client, world, new_matter, run_jobs)
    r = await client.post(
        "/v1/contracts/ask",
        json={"question": "Which contracts end soon?", "matter_id": mid},
        headers=world.associate_a.headers,
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["total"] == 1 and out["considered"] == 1 and out["model"]
    assert "[S1]" in out["answer"]
    [src] = out["sources"]
    assert src["ref"] == "S1" and src["matter_id"] == mid and src["expiry_date"] == END.isoformat()

    r = await client.post(
        "/v1/contracts/ask", json={"question": "Which contracts end soon?"}, headers=world.associate_a.headers
    )
    assert r.status_code == 200 and r.json()["total"] >= 1
    r = await client.post(
        "/v1/contracts/ask", json={"question": "Any?", "matter_id": mid}, headers=world.partner_b.headers
    )
    assert r.status_code == 404
    r = await client.post("/v1/contracts/ask", json={"question": "?"}, headers=world.associate_a.headers)
    assert r.status_code == 422


def _contract(title: str, end: date | None, **kw: Any) -> ContractOut:
    base: dict[str, Any] = {
        "id": "00000000-0000-0000-0000-000000000001",
        "matter_id": "00000000-0000-0000-0000-000000000002",
        "matter_title": "M",
        "document_id": None,
        "document_title": None,
        "title": title,
        "parties": None,
        "value": None,
        "effective_date": None,
        "expiry_date": end,
        "term": None,
        "renewal": None,
        "notice_count": None,
        "notice_unit": None,
        "notice_deadline": None,
        "terminated_on": None,
        "notes": None,
        "state": "active",
        "days_left": None,
        "evidence": {},
        "confirmed_by": None,
        "confirmed_at": None,
        "updated_at": "2026-01-01T00:00:00Z",
        "can_edit": True,
        "access": "edit",
        "stage": "signed",
        "draft_id": None,
        "contract_type": None,
        "owner": None,
        "department": None,
        "counterparty": None,
        "client": "Client",
        "amount": None,
        "currency": None,
        "signed_on": None,
        "ends_on": end,
    }
    return ContractOut(**{**base, **kw})


def test_citations_are_read_in_order_once() -> None:
    assert cited("Two leases [S2], [S1] and again [S2, S3]. Not [X1].") == ["S2", "S1", "S3"]
    assert cited("Nothing cited.") == []


def test_citations_in_round_brackets_count_too() -> None:
    # gpt-oss sometimes writes (S3) although the prompt asks for [S3]
    answer = brackets("Saket showroom lease (S3) ends 14 Feb 2027; also (S1, S2). Rent (plus GST) is due.")
    assert answer == "Saket showroom lease [S3] ends 14 Feb 2027; also [S1, S2]. Rent (plus GST) is due."
    assert cited(answer) == ["S3", "S1", "S2"]


def test_a_date_no_cited_contract_holds_is_flagged() -> None:
    end = date(2027, 2, 14)
    c = _contract("Lease", end, notice_deadline=date(2026, 12, 31))
    assert odd_dates("It ends on 14 February 2027; notice by 31 December 2026 [S1].", [c]) == []
    assert odd_dates("Give notice by 30 January 2027 [S1].", [c]) == [date(2027, 1, 30)]
    assert odd_dates("Notice by\u202f30\u202fJan\u202f2027 [S1].", [c]) == [date(2027, 1, 30)]


def test_a_long_register_is_cut_to_what_the_question_is_about() -> None:
    soon = today() + timedelta(days=10)
    many = [_contract(f"Supply contract {i}", soon) for i in range(150)]
    many[140] = _contract("Saket showroom lease", soon)
    chosen = pick(many, "When does the Saket lease end?")
    assert len(chosen) == 120 and chosen[0].title == "Saket showroom lease"
    assert pick(many[:5], "anything") == many[:5]
