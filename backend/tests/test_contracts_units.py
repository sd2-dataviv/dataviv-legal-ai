"""CTR-02..04, CTR-07: dates, periods, what counts as evidence, and the calendar file. No database."""

import uuid
from datetime import date, timedelta
from typing import Any

import pytest

from app.modules.assistant.verify import figures
from app.modules.contracts.calendar import _fold
from app.modules.contracts.dates import (
    Period,
    contract_state,
    end_of_term,
    find_dates,
    notice_deadline,
    notice_period,
    parse_period,
)
from app.modules.contracts.extract import (
    QUESTIONS,
    _on_contract,
    batches,
    check_deadline,
    match_earlier,
    merge_terms,
    passed_over,
    read_terms,
)
from app.modules.contracts.models import Contract, Deadline
from app.modules.review.extract import FieldAnswer, Passage
from app.modules.vault.models import Chunk

NOW = date(2026, 12, 10)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("thirty (30) days", Period(30, "days")),
        ("30 (thirty) days' written notice", Period(30, "days")),
        ("eleven months", Period(11, "months")),
        ("thirty-six months", Period(36, "months")),
        ("one hundred and eighty days", Period(180, "days")),  # never 80
        ("two years and six months", Period(30, "months")),
        ("a period of 3 (three) years", Period(36, "months")),
        ("two weeks", Period(14, "days")),
        ("30 working days", None),  # needs a holiday calendar
        ("1,095 days", None),  # never 95
        ("1.5 years", None),
        ("reasonable notice", None),
    ],
)
def test_periods(text: str, expected: Period | None) -> None:
    assert parse_period(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "shall renew for successive periods of one year unless either party gives not less than "
            "ninety (90) days' written notice of non-renewal",
            Period(90, "days"),
        ),
        ("by a notice in writing of thirty days before the end of the one year term", Period(30, "days")),
        ("for one year, on 30 working days' notice", None),  # never the year
        ("ninety days", Period(90, "days")),
        ("one year or ninety days", None),  # no telling which
        ("thirty\u2011six months notice", Period(36, "months")),
    ],
)
def test_the_notice_period_is_the_one_next_to_the_word_notice(text: str, expected: Period | None) -> None:
    assert notice_period(text) == expected


@pytest.mark.parametrize("dash", ["-", "\u2011", "\u2013", " - ", " to "])
def test_both_ends_of_a_date_range_are_found(dash: str) -> None:
    ends = [date(2026, 4, 1), date(2027, 3, 31)]
    assert find_dates(f"01/04/2026{dash}31/03/2027") == ends
    assert find_dates(f"01.04.26{dash}31.03.27") == ends


def test_dates_as_indian_documents_write_them() -> None:
    text = (
        "1st day of April, 2026; 31 March 2027; 31-Mar-2028; 05/06/2027; 01.04.27; March 5, 2029; "
        "2030-01-02; clause 3.1.10; 31/02/2027; December 2031"
    )
    assert find_dates(text) == [
        date(2026, 4, 1),
        date(2027, 3, 31),
        date(2027, 4, 1),
        date(2027, 6, 5),  # day first
        date(2028, 3, 31),
        date(2029, 3, 5),
        date(2030, 1, 2),
    ]


def test_terms_and_notice_count_to_the_safe_side() -> None:
    assert end_of_term(date(2026, 4, 1), Period(11, "months")) == date(2027, 2, 28)
    assert end_of_term(date(2024, 2, 29), Period(12, "months")) == date(2025, 2, 27)
    assert notice_deadline(date(2027, 3, 31), 90, "days") == date(2026, 12, 31)
    assert notice_deadline(date(2027, 3, 31), 1, "months") == date(2027, 2, 28)  # a month is not 30 days
    assert notice_deadline(date(2027, 3, 31), None, None) is None
    assert notice_deadline(None, 30, "days") is None


def test_contract_states() -> None:
    def state(expiry: date | None, renewal: str | None = None, ended: date | None = None) -> str:
        return contract_state(expiry, renewal, ended, NOW, 90)

    assert state(NOW) == "expiring"  # the last day still counts
    assert state(NOW + timedelta(days=91)) == "active"
    assert state(NOW - timedelta(days=1)) == "expired"
    assert state(NOW - timedelta(days=1), "auto") == "check_renewal"
    assert state(None) == "no_end_date"
    assert state(NOW + timedelta(days=200), ended=NOW) == "terminated"
    # terminated from a later day: it ends then, and is ending soon until it does (gap B3)
    assert state(NOW + timedelta(days=200), ended=NOW + timedelta(days=5)) == "expiring"
    assert state(NOW + timedelta(days=400), ended=NOW + timedelta(days=200)) == "active"
    assert state(NOW - timedelta(days=1), "auto", ended=NOW + timedelta(days=5)) == "expiring"
    assert contract_state(NOW, None, None, NOW, 90, "in_review") == "pending"


# --------------------------------------------------------------------------- reading terms


def answers(passage: str, **given: tuple[str, str | None]) -> dict[str, FieldAnswer]:
    """given: field → (quote, normalised value); anything else is "not stated"."""
    p = Passage("S1", uuid.uuid4(), 2, 2, passage)
    out = {k: FieldAnswer("not_found", answer="Not stated") for k in QUESTIONS}
    for k, (quote, value) in given.items():
        out[k] = FieldAnswer("done", quote, value, quote, p, True, None)
    return out


LEASE = (
    "The lease commences on 1 April 2026 for a term of eleven months. It expires on 28 February 2027. "
    "Either party may give sixty days notice."
)


def test_a_stated_end_date_wins_and_is_verified() -> None:
    values, proofs = read_terms(
        answers(
            LEASE,
            effective_date=("commences on 1 April 2026", "2026-04-01"),
            expiry_date=("expires on 28 February 2027", "2027-02-28"),
            term=("a term of eleven months", None),
            notice=("sixty days notice", None),
        )
    )
    assert values["expiry_date"] == date(2027, 2, 28) and proofs["expiry_date"]["verified"] is True
    assert values["notice"] == (60, "days") and proofs["notice"]["page_from"] == 2


def test_our_arithmetic_replaces_the_models_and_says_so() -> None:
    values, proofs = read_terms(
        answers(
            LEASE,
            effective_date=("commences on 1 April 2026", "2026-04-01"),
            expiry_date=("a term of eleven months", "2027-03-01"),  # the model added it up, wrongly
            term=("a term of eleven months", None),
        )
    )
    assert values["expiry_date"] == date(2027, 2, 28)
    assert proofs["expiry_date"]["verified"] is False and "Worked out" in proofs["expiry_date"]["flag"]


def test_working_days_notice_is_left_to_a_person_with_the_reason() -> None:
    values, proofs = read_terms(
        answers("On 30 working days notice.", notice=("30 working days notice", None))
    )
    assert "notice" not in values and "by hand" in proofs["notice"]["flag"]


def test_an_inexact_quote_never_loses_a_notice() -> None:
    """Found with the live model: it wrote a non-breaking hyphen and the 90-day notice disappeared."""
    clause = (
        "It shall renew for one year unless a party gives ninety (90) days' written notice of non-renewal."
    )
    given = answers(clause, notice=("ninety (90) days\u2019 written notice of non\u2011renewal", None))
    values, proofs = read_terms(given)
    assert values["notice"] == (90, "days") and proofs["notice"]["verified"] is True

    given["notice"].quote, given["notice"].answer = "ninety days notice must be given", "ninety days"
    values, proofs = read_terms(given)
    assert values["notice"] == (90, "days") and proofs["notice"]["verified"] is False
    assert proofs["notice"]["quote"] == clause and "check" in proofs["notice"]["flag"]

    given["notice"].answer = "forty days"  # the document says no such thing
    values, proofs = read_terms(given)
    assert "notice" not in values and "by hand" in proofs["notice"]["flag"]


def test_an_inexact_quote_of_the_term_does_not_lose_the_end_date() -> None:
    """Seen live: right answer, quote not word for word, and the contract had no end date at all."""
    given = answers(LEASE, effective_date=("commences on 1 April 2026", "2026-04-01"))
    said = FieldAnswer("done", "eleven months", None, "for eleven months from commencement", None, False, "x")
    said.passage = given["effective_date"].passage
    values, proofs = read_terms({**given, "term": said})
    assert values["expiry_date"] == date(2027, 2, 28) and proofs["expiry_date"]["verified"] is False
    assert (
        "Worked out" in proofs["expiry_date"]["flag"]
        and "term of eleven months" in proofs["expiry_date"]["quote"]
    )

    said.answer = "twelve months"  # the document says no such thing
    values, _ = read_terms({**given, "term": said})
    assert "expiry_date" not in values


def test_a_right_quote_with_the_wrong_passage_number_is_put_right() -> None:
    """Found with the live model: the notice clause, word for word, cited to the fee clause."""
    right = Passage("S1", uuid.uuid4(), 3, 3, "Either party may terminate this agreement.")
    raw = {"title": "Pay", "kind": "payment", "due_date": "2027-01-15", "source": "S1"}
    pay = Passage("S2", uuid.uuid4(), 5, 5, "The Client shall pay on or before 15.01.2027.")
    got = check_deadline({**raw, "quote": "shall pay on or before 15.01.2027"}, {"S1": right, "S2": pay}, NOW)
    assert got and got["verified"] is True and got["page_from"] == 5


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Rs. 85,000/- per month", ["85000"]),  # was read as 85
        ("a deposit of Rs. 5,00,000/-.", ["500000"]),
        ("clause 12.1, 30 days", ["12.1", "30"]),
        ("on 12/03/2026", []),
    ],
)
def test_amounts_in_indian_notation_are_read_whole(text: str, expected: list[str]) -> None:
    assert figures(text) == expected


def test_the_signing_date_is_only_a_fallback_start() -> None:
    text = (
        "Signed on 25 June 2026. The licence commences on 1 July 2026. "
        "There is a lock-in of six months in the term of eleven months."
    )
    given = answers(
        text,
        signed=("Signed on 25 June 2026", "2026-06-25"),
        effective_date=("commences on 1 July 2026", "2026-07-01"),
        term=("a lock-in of six months in the term of eleven months", None),
    )
    given["term"].answer = "Eleven months"  # not the six of the lock-in
    values, proofs = read_terms(given)
    assert (values["effective_date"], values["expiry_date"]) == (date(2026, 7, 1), date(2027, 5, 31))
    assert proofs["effective_date"]["flag"] is None and "signed" not in values

    given["effective_date"] = FieldAnswer("not_found", answer="Not stated")
    values, proofs = read_terms(given)
    assert values["effective_date"] == date(2026, 6, 25) and "signed" in proofs["effective_date"]["flag"]
    assert "start date needs checking" in proofs["expiry_date"]["flag"]


def test_an_end_before_the_start_is_left_blank_with_the_reason() -> None:
    values, proofs = read_terms(
        answers(
            LEASE,
            effective_date=("expires on 28 February 2027", "2027-02-28"),
            expiry_date=("commences on 1 April 2026", "2026-04-01"),
        )
    )
    assert "expiry_date" not in values and "01 April 2026" in proofs["expiry_date"]["flag"]


def contract(**kw: Any) -> Contract:
    blank = dict.fromkeys(("parties", "value", "effective_date", "expiry_date", "term", "renewal"))
    return Contract(**{**blank, "notice_count": None, "notice_unit": None, "evidence": {}, **kw})


def test_a_later_reading_never_overwrites_a_person() -> None:
    _, proof = read_terms(answers(LEASE, expiry_date=("expires on 28 February 2027", "2027-02-28")))
    typed = contract(expiry_date=date(2027, 6, 30), evidence={"expiry_date": {"edited": True}})
    assert merge_terms(typed, {"expiry_date": date(2027, 2, 28), "renewal": "auto"}, {**proof, "renewal": {}})
    assert typed.expiry_date == date(2027, 6, 30) and typed.renewal == "auto"  # blanks are still filled
    assert typed.evidence["expiry_date"]["conflict"] == "The document now reads: 28 February 2027"

    confirmed = contract(expiry_date=date(2027, 6, 30), confirmed_by=uuid.uuid4())
    assert merge_terms(confirmed, {"expiry_date": date(2027, 2, 28)}, proof) is False
    assert confirmed.expiry_date == date(2027, 6, 30) and confirmed.evidence["expiry_date"]["conflict"]


# --------------------------------------------------------------------------- dates in any document


def test_only_dates_the_document_backs_are_kept() -> None:
    p = Passage("S1", uuid.uuid4(), 4, 4, "A & B shall pay Rs. 5,00,000 on or before 15 January 2027.")
    good = {
        "title": "Second instalment",
        "kind": "payment",
        "due_date": "2027-01-15",
        "quote": "A &amp; B shall pay Rs. 5,00,000 on or before 15 January 2027",  # copied from the escaped prompt
        "source": "S1",
    }

    def check(**change: str) -> dict[str, Any] | None:
        return check_deadline({**good, **change}, {"S1": p}, NOW)

    kept = check()
    assert kept and kept["verified"] is True and kept["flag"] is None and kept["page_from"] == 4
    worked_out = check(due_date="2027-01-20")
    assert worked_out and worked_out["verified"] is False and worked_out["flag"]
    misquoted = check(quote="shall pay on 15 January 2027 in gold")  # real date, wrong words: show ours
    assert misquoted and misquoted["verified"] is False and misquoted["flag"]
    assert misquoted["quote"] in p.text and "15 January 2027" in misquoted["quote"]
    assert check(quote="shall pay in gold", due_date="2027-01-20") is None  # neither words nor date are there
    renumbered = check(source="S9")  # no such passage, but the words are in this one
    assert renumbered and renumbered["chunk_id"] == p.chunk_id and renumbered["verified"] is True
    assert check(source="S9", quote="shall pay on 15 January 2027 in gold") is None
    assert check(due_date="2026-12-09") is None  # yesterday
    assert check(due_date="soon") is None


@pytest.mark.parametrize(
    ("quote", "kind"),
    [
        ("List before the Joint Registrar on 11 February 2027", "hearing"),
        ("Re-notify on 11 February 2027", "hearing"),
        ("List the matter again on 11 February 2027", "hearing"),
        ("give a list of assets on 11 February 2027", "obligation"),
        ("shares to be listed on the exchange by 11 February 2027", "obligation"),
    ],
)
def test_a_court_listing_is_a_hearing(quote: str, kind: str) -> None:
    raw = {"title": "x", "kind": "obligation", "due_date": "2027-02-11", "quote": quote, "source": "S1"}
    got = check_deadline(raw, {"S1": Passage("S1", uuid.uuid4(), 1, 1, quote + ".")}, NOW)
    assert got and got["kind"] == kind


def test_the_contracts_own_dates_are_not_listed_twice() -> None:
    c = contract(expiry_date=date(2027, 3, 31), notice_count=90, notice_unit="days", renewal="auto")
    end, clause = date(2027, 3, 31), "not less than ninety (90) days' written notice of non-renewal"
    for day in (date(2026, 12, 31), date(2027, 1, 2)):  # the live model's own sums, one of them late
        assert _on_contract(found(day, clause, "obligation"), c)
    until = "This Agreement shall continue until 31 March 2027"
    assert _on_contract(found(end, until, "limitation"), c)

    # Other things due on the same days are deadlines of their own
    assert not _on_contract(found(end, "shall return all equipment by 31 March 2027", "obligation"), c)
    assert not _on_contract(found(end, "pay the last instalment by 31 March 2027"), c)
    assert not _on_contract(found(date(2026, 12, 31), "send the 90 days' notice by 31.12.2026", "other"), c)
    assert not _on_contract(found(date(2027, 1, 9), "cure within thirty days of notice", "obligation"), c)
    # With no notice on the contract, the model's is the only one there is
    assert not _on_contract(found(date(2026, 12, 31), clause, "obligation"), contract(expiry_date=end))


def test_a_written_date_the_model_passes_over_is_listed_anyway() -> None:
    """Found in the browser test: the live model returned nothing at all for this page."""
    page = (
        "UNDERTAKING\n\n1. The undersigned undertakes to complete the repair works at Okhla on or\n"
        "before 20 January 2027 and to bear the costs. Signed on 1 December 2026.\n"
        "2. The first part is due on 5 January 2027 and the second on 5 February\n2027."
    )
    p = Passage("S1", uuid.uuid4(), 1, 1, page)
    got = passed_over([p], [], NOW)
    assert [x["due_date"] for x in got] == [date(2027, 1, 20), date(2027, 1, 5), date(2027, 2, 5)]
    assert "repair works at Okhla on or before 20 January 2027" in got[0]["quote"] and got[0]["flag"]

    named = [found(date(2027, 1, 20), "complete the repair works at Okhla on or before 20 January 2027")]
    assert [x["due_date"] for x in passed_over([p], named, NOW)] == [date(2027, 1, 5), date(2027, 2, 5)]
    elsewhere = [found(date(2027, 1, 20), "Pay the fee by 20 January 2027")]  # same day, another matter
    assert len(passed_over([p], elsewhere, NOW)) == 3


def test_only_passages_with_dates_ahead_are_sent_and_none_is_left_out() -> None:
    texts = ["Signed on 1 March 2020.", "Pay by 1 May 2027.", "No date here.", "Hearing on 02/06/2027."]
    chunks = [Chunk(id=uuid.uuid4(), text=t, page_from=i, page_to=i, ordinal=i) for i, t in enumerate(texts)]
    assert [[p.text for p in g] for g in batches(chunks, NOW, 10_000)] == [[texts[1], texts[3]]]
    assert [[p.key for p in g] for g in batches(chunks, NOW, 20)] == [["S1"], ["S1"]]


def found(due: date, quote: str, kind: str = "payment") -> dict[str, Any]:
    return {"due_date": due, "quote": quote, "kind": kind}


def test_reading_again_pairs_one_to_one() -> None:
    d = date(2027, 5, 1)
    old = Deadline(due_date=d, quote="Pay rent by 1 May 2027", kind="payment")
    same, second = found(d, "pay rent by 1 May 2027", "obligation"), found(d, "Pay the deposit by 1 May 2027")
    new, pairs, missing = match_earlier([second, same], [old])
    assert new == [second] and pairs == [(old, same)] and missing == []  # the second payment is not lost

    corrected = Deadline(
        due_date=date(2027, 5, 9), quote=old.quote, kind="payment", confirmed_by=uuid.uuid4()
    )
    assert (
        match_earlier([same], [corrected])[0] == []
    )  # a person moved it: the old date is not proposed again
    assert match_earlier([], [old])[2] == [old]


def test_calendar_lines_fold_without_breaking_hindi() -> None:
    line = "SUMMARY:" + "किराया भुगतान " * 12
    parts = _fold(line).split("\r\n")
    assert len(parts) > 1 and all(len(x.encode()) <= 75 for x in parts)
    assert parts[0] + "".join(x[1:] for x in parts[1:]) == line


def test_first_guesses_at_type_and_counterparty() -> None:
    from app.modules.contracts.lifecycle import guess_counterparty, guess_type

    assert guess_type("Brightloom IT services agreement") == "services"
    assert guess_type("Leave and licence agreement - Saket") == "lease"
    assert guess_type("Parking licence (dummy)") == "licence"
    assert guess_type("Mutual NDA", None) == "nda"
    assert guess_type("Courier contract 2025") == "services"
    assert guess_type("Office furniture") is None
    parties = "Kalpana Handlooms LLP and Brightloom Tech Solutions Pvt. Ltd."
    assert (
        guess_counterparty(parties, "Kalpana Handlooms LLP (dummy)") == "Brightloom Tech Solutions Pvt. Ltd"
    )
    assert guess_counterparty(parties, "Someone else") is None  # both are strangers: do not guess
    assert guess_counterparty("Kalpana Handlooms LLP", "Kalpana Handlooms LLP") is None
