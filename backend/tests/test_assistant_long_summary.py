"""Summarise reads a long contract in parts and says plainly how much it read (gap B14). Offline model."""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from httpx import AsyncClient

from app.core.config import get_settings
from tests.conftest import World
from tests.test_assistant_api import ask, new_thread
from tests.test_vault_api import upload

RunJobs = Callable[[], Awaitable[int]]

# Sixty clauses of about 700 characters each: well over one context budget (9,000 characters)
LONG_CONTRACT = (
    "MASTER SERVICES AGREEMENT\n\nThis Agreement is made between Acme Pvt Ltd and Beta LLP.\n\n"
    + "\f".join(
        f"CLAUSE {n} - MILESTONE {n}\nThe Supplier shall deliver milestone {n} within {n + 10} days of the order; "
        f"the Customer shall pay {n} thousand rupees for milestone {n}. "
        + "The parties shall act in good faith and keep records of the work for audit. " * 7
        + "\n"
        for n in range(1, 61)
    )
)


async def long_matter(client: AsyncClient, world: World, matter: dict[str, Any], run_jobs: RunJobs) -> str:
    mid = str(matter["id"])
    await upload(client, mid, world.partner_a.headers, ("msa.txt", LONG_CONTRACT.encode()))
    await run_jobs()
    return mid


async def test_a_long_contract_is_summarised_in_parts(
    client: AsyncClient, world: World, new_matter: dict[str, Any], run_jobs: RunJobs
) -> None:
    mid = await long_matter(client, world, new_matter, run_jobs)
    h = world.partner_a.headers
    tid = await new_thread(client, mid, h)
    ev = await ask(client, tid, h, content="Summarise the agreement", mode="summarise")
    kinds = [k for k, _ in ev]
    assert kinds[0] == "meta" and kinds[-1] == "done", ev[-1]
    notices = [d["text"] for k, d in ev if k == "notice"]
    assert any("part 1 of" in n for n in notices) and notices[-1].startswith("Putting the summary")
    sources = ev[0][1]["sources"]
    # The end of the contract is read, not just the start
    assert any("CLAUSE 60" in (s["section_path"] or "") for s in sources)
    assert max(s["page_to"] for s in sources) == 60
    done = ev[-1][1]
    coverage = done["verification"]["coverage"]
    assert coverage["complete"] and coverage["parts"] > 1
    assert "Note:" not in done["content"]
    cited = {k for s in done["sentences"] for k in s["cites"]}
    assert cited and cited <= {s["key"] for s in sources}
    assert done["verification"]["unsupported"] == 0


async def test_beyond_the_limit_the_answer_says_what_was_read(
    client: AsyncClient,
    world: World,
    new_matter: dict[str, Any],
    run_jobs: RunJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mid = await long_matter(client, world, new_matter, run_jobs)
    monkeypatch.setattr(get_settings(), "assistant_summary_max_parts", 2)
    h = world.partner_a.headers
    tid = await new_thread(client, mid, h)
    ev = await ask(client, tid, h, content="Summarise", mode="summarise")
    done = ev[-1][1]
    assert done["status"] == "complete"
    coverage = done["verification"]["coverage"]
    assert not coverage["complete"] and coverage["parts"] == 2
    [doc] = coverage["documents"]
    assert 0 < doc["read"] < doc["passages"] and doc["read_to_page"] < doc["pages"] == 60
    note = done["content"].split("\n\n")[-1]
    assert note.startswith("Note: this summary does not cover everything.")
    assert f"pages 1 to {doc['read_to_page']} of 60" in note and "not read" in note
    # The note is our statement about the reading, so it is not counted against the answer
    assert done["verification"]["unsupported"] == 0
    assert all(s["label"] == "uncited" for s in done["sentences"] if s["text"].startswith("Note:"))
