# Step 7 — Contracts and deadlines

**Implements:** CTR-01..08 · **Decision:** ADR-022 · **Status:** done, 10 December 2026

A register of the contracts in each matter (parties, start, end, renewal, notice, value) and one list of everything
with a date: contract ends, last days to give notice, payments, hearings, filings. The AI reads the dates from the
matter's documents and shows the words and page each came from. A person checks and confirms them.

## Using it
1. Open a matter, go to **Contracts & dates** and press **Find contracts and dates**. Progress is shown per document.
2. Check each proposal. The page link opens the passage. An amber line says what is in doubt.
   - Deadlines: **Confirm**, or **Edit** to correct. **Dismiss** what does not matter.
   - Contracts: correct the terms, then **I have checked these terms**.
3. **Contracts & deadlines** in the top bar shows the same across every matter you can open. Its badge counts what is
   overdue or due within 7 days.
4. **Calendar file** gives Outlook, Google Calendar or a phone every open deadline with a reminder. **Excel** gives the
   register and the deadlines. Both are snapshots: export again after changes.

Contracts and deadlines can also be added by hand, without a document.

## How dates are read (`backend/app/modules/contracts/extract.py`)
- **Agreements**: one model call for the terms, through the review table's extractor. Only documents classified as an
  agreement are treated as contracts, unless the request says otherwise (`as_contracts`).
- **Every document**: only passages that contain a date from today onwards are sent, up to
  `DATAVIV_DEADLINE_MAX_CALLS` calls (default 12). If a document needs more, the page from which it was not read is shown.
- **Dates the model passes over**: its answer is compared with every date from today onwards written in those
  passages. One it left out is listed anyway, with its sentence and a flag.
- **Scanned pages** without readable text are named in the tab, also when the rest of the document was read.
- **Evidence**: a date is verified when its quote is in the passage and states that date. If the quote is inexact but the
  passage contains the date, the date is kept with the document's own sentence and a flag. If neither is there, it is
  dropped and counted in the audit event.

## Rules for dates (`dates.py`, `sync.py`)
| Case | Rule |
|---|---|
| End date written in the document | Used as it is |
| Only a term ("eleven months") | Start + term − 1 day, flagged "worked out" |
| No start date | The signing date, flagged |
| Last day for notice | End date − notice period. Months are calendar months. Not created if the contract does not renew |
| Notice in working, business or court days | Left blank with the reason: it needs a holiday calendar |
| 05/06/2027 | 5 June (day first) |
| Automatic renewal and the end date has passed | Status "Renewed? Check": someone enters the new end date |
| Contract corrected, renewed or terminated | Its own two deadlines move or close with it |
| Document uploaded again | Read again on request. Values a person entered or confirmed stay; a different reading is shown beside them |

"Today" is the date in India. A contract is "ending soon" within `DATAVIV_CONTRACT_EXPIRING_DAYS` (default 90).

## API
| Method | Path | |
|---|---|---|
| GET | `/v1/contracts?matter_id=&state=&q=` | Register, soonest end first |
| POST | `/v1/matters/{id}/contracts` | Add by hand |
| GET, PATCH, DELETE | `/v1/contracts/{id}` | Terms with evidence and deadlines; correct; remove from the register |
| POST | `/v1/contracts/{id}/confirm` | The terms have been checked |
| GET | `/v1/contracts/export` | Excel: contracts and deadlines |
| GET | `/v1/deadlines?matter_id=&status=&within_days=&overdue=&to_check=&mine=` | Earliest first |
| GET | `/v1/deadlines/summary` | Counts for the tiles and the badge |
| GET | `/v1/deadlines/calendar.ics` | Open deadlines with reminders |
| POST | `/v1/matters/{id}/deadlines` | Add by hand |
| PATCH | `/v1/deadlines/{id}` | Correct, confirm, assign, complete, dismiss, reopen |
| GET, POST | `/v1/matters/{id}/deadline-scan` | Reading status; read the unread documents (or the ones given) |

Without `matter_id`, lists cover the matters the caller can open and no others. Viewers read; leads, partners and
members change; everyone else gets 404.

## Data (`migrations/sql/0013_contracts.sql`)
`contracts` (terms, plus `evidence` per field as jsonb), `deadlines` (`source`: person, document or contract) and
`deadline_scans` (which version of each document was read, and what went wrong). All three have row-level security, and
`app_user` cannot delete rows. To remove the step: `alembic downgrade 0012`, which drops the three tables and their data.

Audit events: `contract.create / update / confirm / delete / export`, `deadline.create / update / scan / export`, and
`ai.call` with `feature: deadlines`.

## Verified
- Full suite: 236 passed, 1 skipped (Qdrant integration). ruff, mypy and `tsc` are clean. The tests for this step are
  `tests/test_contracts_units.py` (dates, evidence, rules) and `tests/test_contracts_api.py` (end to end, offline model).
- Live on `gpt-oss:20b` (Ollama, 192.168.0.84) with three short made-up documents: an 11-month licence, a services
  agreement and a court order. In the last run every start, end, notice and written date was right. Earlier runs led to
  these fixes, each with a test:

  | The model did this | Now |
  |---|---|
  | Wrote a non-breaking hyphen in a quote, so a 90-day notice was lost | All hyphens compare equal (`review/normalise.py`) |
  | Quoted exactly but gave the wrong passage number | The passage that holds the quote is cited |
  | Took the signing date as the start | Asked separately, used only if there is no start date |
  | Worked out the last day for notice itself, up to two days late | Our date only; the model's is discarded |
  | Returned nothing for a page with a plain date | Listed by our own check, flagged |

- The answer checker read `Rs. 85,000/-` as 85. Fixed in `assistant/verify.py`, so it also applies to the Assistant and
  review tables.
- End to end in a browser (Edge, live model, test database), 66 checks: new matter, members, upload of a four-page
  PDF lease, a Word contract, an order, a letter, a part-scanned PDF and an image; reading with a page reload in the
  middle; sources; confirm, assign, complete, reopen, dismiss; renewal, termination and its undoing; exports; a new
  version of a document; viewer and other-firm access. It found the last problem in the table, unreported scanned
  pages and quotes not highlighted in the source panel, all fixed. The script is not part of the repository.

## Known limits
- **Nothing is sent.** There are no e-mail or phone reminders: use the badge and the calendar file.
- **Reading is started by a person**, not on upload. The tab shows how many documents are unread.
- **Periods without a written date** ("within two weeks thereafter") are found in some runs and not in others, and are
  always flagged. Recurring dates ("by the 5th of each month") are not expanded. Add these by hand.
- **No holiday calendar**: court holidays and working days are not taken into account.
- **Checked on made-up documents of up to four pages.** Try it on real agreements, long ones too, before relying on it.
- **Scans need OCR**, and no OCR service is set up here, so scanned pages are reported but not read.
- **Speed**: the three documents took about 4 minutes, because that Ollama server was running the model almost
  entirely on its CPU.
- The Assistant does not answer from this list yet (AST-07).
