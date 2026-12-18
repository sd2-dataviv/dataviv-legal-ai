"""REV: which passage an answer is really from. No database."""

import json
import uuid
from typing import Any

import pytest

from app.core.llm import Completion
from app.modules.review import extract
from app.modules.review.extract import Field, FieldAnswer, Passage, ask_fields

QUOTE = "by giving one month's prior written notice to the other"
FEE = Passage("S1", uuid.uuid4(), 1, 1, "The Licensee shall pay Rs. 85,000/- per month.")
NOTICE = Passage("S2", uuid.uuid4(), 3, 3, f"14. Either party may terminate this agreement {QUOTE}.")


async def ask(monkeypatch: pytest.MonkeyPatch, quote: str, source: str) -> FieldAnswer:
    found = {"q": "Q1", "found": True, "answer": "One month", "value": None, "quote": quote, "source": source}

    async def reply(*_: Any, **__: Any) -> tuple[Completion, None]:
        return Completion(json.dumps({"answers": [found]}), "stand-in"), None

    monkeypatch.setattr(extract, "complete_with_retry", reply)
    answers, _, error = await ask_fields({}, "Licence", [FEE, NOTICE], [Field("Notice", "What notice?")])
    assert error is None
    return answers[0]


@pytest.mark.parametrize("source", ["S2", "S1", "S14", ""])  # right, another passage, the clause number, none
async def test_an_exact_quote_is_tied_to_the_passage_it_is_from(
    monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    got = await ask(monkeypatch, QUOTE, source)
    assert got.passage is NOTICE and got.verified is True and got.flag is None


async def test_a_quote_that_is_nowhere_stays_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    made_up = await ask(monkeypatch, "by giving ninety days' notice in writing", "S14")
    assert made_up.passage is None and made_up.verified is False and "not supplied" in (made_up.flag or "")
    wrong = await ask(monkeypatch, "by giving ninety days' notice in writing", "S2")
    assert wrong.passage is NOTICE and wrong.verified is False and "word for word" in (wrong.flag or "")


async def test_a_short_quote_is_not_moved_to_another_passage(monkeypatch: pytest.MonkeyPatch) -> None:
    got = await ask(monkeypatch, "one month", "S14")  # could be from anywhere
    assert got.passage is None and got.verified is False
