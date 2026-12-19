# Step 11 — Contract lifecycle, honest figures, bulk intake and talking to contracts

**Closes:** gaps A2–A5, B1–B7, B9–B11, C9, C10, C12–C14, C16, C17, C26 (Ask) · **Status:** done, 19 December 2026 ·
**Migration:** 0016

Plan and order of work: `roadmap.md` (Stream 1). Each item's status is in `gaps.md`.

## Using it

1. **A contract from first draft to signature.**
   - **Add a contract** offers a *Stage*: drafting, in review, approved, out for signature or signed. A contract that
     is not signed shows as *Not signed yet* and has no deadlines: its dates are not binding yet.
   - A contract registered with its matter draft (`draft_id`) follows the draft. Its stage moves as the draft is
     reviewed, approved and sent for signature. A contract draft joins the register as soon as it is created.
   - When the envelope comes back completed, the contract is marked signed, the signed PDF becomes its document,
     and within a minute the worker reads it for dates. Nobody presses "Find contracts and dates".
2. **What kind of contract, and whose.** Each contract has a *Type*, an *Owner in the firm*, a *Department*, a
   *Counterparty* and a *Value as a number* with a currency, beside the value as written. When a document is read,
   the type is guessed from the title and the counterparty from the parties (the party that is not the matter's
   client); both can be changed.
3. **Renewals and terminations** are actions on a signed contract:
   - **Record a renewal…** takes the new end date. The open dates of the old term are marked done by you and kept.
     The new term's end and last day to give notice become new deadlines.
   - **Terminate…** takes the day it ends, which may be later. Until then the contract stays live, shows as *Ending
     soon* when that day is near, and its end is a deadline and on the 12-month chart.
   - **History** lists what happened to the contract: added, signed, renewed, terminated, with who and when.
4. **Lists and saved views.** The Contracts list filters by status, stage, type, owner, *Mine*, client, end dates,
   value, *Shared with me* and *Not checked yet*. Deadlines filter by kind, due dates, *Contracts only* and *Shared
   with me*. A saved view keeps every filter.
5. **Dashboard.**
   - Every tile, every state bar and every month of the 12-month chart opens the list filtered to what it counts.
   - The *contracts end soon* tile opens exactly those contracts.
   - New figures: contracts not signed yet; contracts closed (signed, renewed, ended) in the period; contract
     deadlines done with the on-time rate counting those still overdue; and live contracts by type, by owner and by
     client, with their value.
   - Contracts shared with you are counted too.
6. **Sharing.** Share with several colleagues at once, until a date, and optionally with the document: they then
   open it from the contract page (`GET /v1/contracts/{id}/document`), never the matter's other documents. Sharing
   again with someone changes their share.
7. **Bulk intake.**
   - **Read every matter** (firm-wide Contracts & deadlines) reads every unread document in every matter you can
     change.
   - **Import a register…** (in a matter) takes an Excel workbook or a CSV file. The first row names the columns; a
     Title column is needed. Rows already on the register are skipped, and each row with a problem is listed with
     the reason.
   - New agreements are read for dates by themselves for `DATAVIV_CONTRACTS_AUTO_READ_DAYS` days after they are
     indexed (default 2; 0 = only contracts' own documents, such as signed copies).
8. **Talking to contracts.**
   - *Ask* reads the register and the passages of the contracts' documents that bear on the question. "Which
     contracts have no liability cap?" is answered contract by contract, and a contract whose document was searched
     with nothing found is reported as such.
   - Follow-up questions remember the conversation. *Earlier conversations* reopens one.
   - On a contract's page, *Ask about this contract* reads its whole document (or its opening and the relevant
     passages when long).
   - *Clauses* lists the document's headings with links to each passage. *Check against a playbook* runs the firm's
     playbook check on the contract's text.
   - Agents have a `list_contracts` tool (the matter researcher and due diligence agents use it).
9. **Reminder e-mails** go to the matter's leads when the assignee is walled off, taken off the matter or switched
   off. A date the AI read and nobody checked says *Not checked: read by AI*, and the e-mail says how many need
   checking. Reminders go out as soon as `DATAVIV_SMTP_HOST` and `DATAVIV_SMTP_FROM` are set (`DATAVIV_MAIL_BACKEND`
   defaults to `auto`; `none` turns them off). A closed matter's dates get no reminders.

## How the figures are counted (`modules/insights/service.py`)

- Only contract work: deadlines of a contract, plus payment and obligation dates; approvals of contract drafts
  (kind `contract`, or a draft on the register) and of workflows whose name contains "contract". Hearings, filings
  and other approvals are left out.
- *Contracts closed* = contract events `signed`, `renewed` and `terminated` in the period, credited to the person
  who did them. Contracts that reached their end without automatic renewal in the period also count as ended.
- *Checked* counts a confirmed contract once, plus dates found in documents that someone confirmed. A contract's own
  two dates are not counted again.
- *On-time rate* = deadlines done on or before their date ÷ (deadlines done + deadlines still overdue).
- An open firm overview is written to the audit log once per half hour, not on every 30-second refresh.

## API (new or changed)

| Method | Path | What it does |
|---|---|---|
| GET | `/v1/contracts?stage=&contract_type=&owner_id=&mine=&client=&department=&ends_from=&ends_to=&shared=&min_amount=&max_amount=&unchecked=&ending=` | The register, filtered |
| POST | `/v1/matters/{id}/contracts` | Now also `stage`, `draft_id`, `contract_type`, `owner_id`, `department`, `counterparty`, `amount`, `currency`, `signed_on` |
| POST | `/v1/contracts/{id}/renew` | `{expiry_date, note}` |
| POST | `/v1/contracts/{id}/end` | `{terminated_on, note}`; may be a later day |
| GET | `/v1/contracts/{id}/clauses` | Headings of its document |
| GET | `/v1/contracts/{id}/text` | Its document's text, for a playbook check |
| GET | `/v1/contracts/{id}/document` | Its document, for the matter team and shares that include it |
| POST | `/v1/contracts/{id}/shares` | `{user_ids, note, expires_on, can_open_document}` (`user_id` still works) |
| POST | `/v1/contracts/ask` | Also `contract_id`, `thread_id`, `read_documents` |
| GET, DELETE | `/v1/contracts/ask/threads[/{id}]` | Your conversations |
| POST | `/v1/deadline-scan` | Read every matter you can change |
| POST | `/v1/matters/{id}/contracts/import` | Excel or CSV upload (`file`) |
| GET | `/v1/deadlines?kind=&assigned_to=&due_from=&due_to=&contracts_only=&shared=` | More filters |

## Data (`migrations/sql/0016_contract_lifecycle.sql`)

- `contracts`: `stage`, `draft_id`, `contract_type`, `owner_id`, `department`, `counterparty`, `amount`,
  `currency`, `signed_on`.
- `contract_events` (RLS): registered, stage, signed, renewed, terminated, with `by_user` (NULL = the system).
  Existing contracts get a `registered` event.
- `deadlines`: one **open** row per contract and kind; closed rows stay as history.
- `contract_shares`: `expires_on`, `can_open_document`.
- `contract_questions` (RLS): each question and answer of a conversation, for its asker only.
- `contract_read_firms(since)`: lets the worker find firms with documents to read, then reads inside each firm.

## Database connections during AI calls

Ask reads what the caller may see in one short transaction, calls the model with no connection held, then saves
the answer and the audit entry in a second transaction (`contracts/ask.py`).

## Tests

`backend/tests/test_contract_lifecycle.py` (renewal history, future termination, past notice dates, stages and
filters, the signed-envelope path to the register, team figures, shared contracts on the dashboard, shares with
end dates and documents, reminder fallback and unchecked dates, Excel/CSV import, reading every matter, Ask with
documents and threads, clause list and text, closed matters, agents' register tool).

## Known limits

- An auto-renewing contract past its end date still needs a person to record the renewal ("Renewed? Check").
- Type and counterparty guesses use the title and the parties only; a person should confirm them.
- Ask reads at most 120 contracts and the passages of 12 of them for a register-wide question; it says when it
  read less.
- Groups and client users cannot receive a contract share; clients use guest links on drafts.
