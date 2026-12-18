# Step 10 — Contract dashboard, team efficiency, firm-wide register, sharing, clauses and reminders

**Implements:** INS-01..03, CTR-09..14, CLS-01..02 · **Status:** in progress, 18 December 2026 · **Migration:** 0015

Fills the gaps found when the contract features were checked against the firm's list:
- a live dashboard and team efficiency for contract work and closures;
- a firm-wide view for administrators, with full contract details (read only);
- questions across all contracts;
- sharing one contract without adding the person to its matter;
- saved views;
- a one-page terms summary in Word;
- a clause library, and a check of a draft against a playbook;
- e-mail reminders for deadlines.

## Using it
1. **Contracts & deadlines → Dashboard** (top bar, or a matter's Contracts & dates tab) shows:
   - totals: contracts, ending soon, overdue deadlines (and how many have nobody assigned), due in 7 days, closed in
     the period with the share on time, approvals decided and the average time to decide;
   - contracts by state; contracts ending and last days to give notice for the next 12 months; deadlines closed per
     week, on time and late;
   - **Team**: per person, open and overdue deadlines assigned to them, deadlines they closed and how many on time,
     contracts and dates they checked, approvals they decided, average time to decide, approvals waiting on them.
   Choose the period (7 days to 12 months). The page refreshes every 30 seconds while the browser tab is in front;
   the Deadlines and Contracts lists do too.
2. **Ask** answers a question about the contract register, for example "Which leases end before June?". Each contract
   it names is a numbered link that opens the contract. A date in the answer that no cited contract holds is flagged.
3. **Firm overview** (top bar, administrators only) shows the same dashboard over every matter in the firm.
4. **Saved views.** On Deadlines or Contracts, set the filters, then **Save view…**. Tick *Share with the firm* to let
   colleagues pick it too. The views list shows *Yours* and *Shared by colleagues*; only the owner can update or
   delete a view.
5. **Terms summary (Word)** on a contract downloads one page: the terms with the words from the document and the page,
   the dates to act on, notes, and who checked the terms.
6. **Shared outside the matter** on a contract (matter lead or partner on the matter): pick a colleague and, if you like,
   why they need it. They see that contract's terms and dates in their Contracts & deadlines, read only, but not the
   matter or its documents. **Stop sharing** removes it; the person who shared it can also stop it.
7. **Drafting studio → a draft → Clauses** (side tab):
   - **Check against a playbook**: choose the playbook and your side. Each playbook clause comes back as *matches*,
     *differs*, *missing* or *not applicable*, with the draft's words and what to change. A quote not found in the draft
     is marked.
   - **Clause library**: search the firm's approved clauses, then insert one at the cursor or copy it. Partners and
     administrators add, edit and retire clauses. An empty library offers 11 starter clauses for Indian practice
     (arbitration seated in India, governing law, confidentiality, limitation of liability, indemnity, termination for
     breach and for convenience, force majeure, notices, personal data, stamp duty), to edit before use.
8. **E-mail reminders.** Once a day, from `DATAVIV_REMINDER_HOUR` (India time), each person gets one e-mail listing
   their deadlines that are overdue or inside the deadline's reminder window (due date minus its *remind days*). A
   deadline goes to the person it is assigned to; an unassigned one goes to the matter's leads. People no longer on the
   matter get nothing. A failed send is tried again at the next sweep that day (the worker sweeps every 10 minutes).

## Who sees what
| View | Scope | Team rows |
|---|---|---|
| Dashboard | the matters you can open (firm admins: every matter they are not walled from), or one matter | partners and admins: everyone on those matters; others: their own row |
| Firm overview | every matter in the firm | every active person except clients |
| Contracts & deadlines | your matters; contracts shared with you; firm admins: every matter they are not walled from | – |
| Ask | the same contracts as Contracts & deadlines | – |

**Firm administrators** read every contract and deadline in the firm with full terms, quotes and dates, except on matters
with an ethical wall that keeps them out. They cannot change a contract or deadline (403: ask the matter lead to add
you to the matter), and they do not get the matter itself, its documents or links into them. Each contract opened this
way is audited as `contract.read_outside_matter`.

**People a contract is shared with** see the same: that contract's terms and dates, read only, no matter and no
documents. A contract cannot be shared with a client, with someone walled from the matter, or with someone already on
the matter. Sharing and unsharing are audited (`contract.share`, `contract.unshare`).

The firm overview holds counts only (`insights.firm_view` in the audit log). Each question to Ask is audited as
`contracts.ask` (counts and model, not the question); each terms summary as `contract.summary_export`; each draft check
as `draft.clause_check`.

## Definitions (`backend/app/modules/insights/service.py`)
- **Closed**: a deadline marked done in the period. It counts for whoever marked it done. Dismissed ones are counted
  apart and are not closures.
- **On time**: done on or before its due date, in Indian time.
- **Checked**: a contract's terms or a deadline confirmed against the document in the period.
- **Approvals decided / time to decide**: draft approvals and workflow approvals decided in the period; hours from the
  request to the decision.
- **Contracts ending**: end date in the month, not terminated. **Last days to give notice**: open notice deadlines.

## Asking the register (`backend/app/modules/contracts/ask.py`)
The model reads the register rows, not the documents: title, matter, parties, value, start, end with days left, state,
term, renewal, notice period with the last day to give notice, and notes. The app works out the dates; the prompt tells
the model to use them and not to count. Up to 120 contracts are sent; a longer register sends the ones sharing words with
the question, then the soonest to end, and the answer says so. Plain text, no JSON schema (INSTAVIV's `gpt-oss:20b`
refuses `json_schema`).

## Checking a draft (`backend/app/modules/clauses/check.py`)
One model call reads the draft (live or saved text, up to 60,000 characters) and the playbook's clauses with the
firm's position for the chosen side, and returns one row per playbook clause. The JSON schema travels in the prompt.
Each quote is looked up in the draft; one that is not there is flagged instead of shown as found.

## Settings (reminders)
| Variable | Default | Meaning |
|---|---|---|
| `DATAVIV_MAIL_BACKEND` | `none` | `none` (reminders off), `smtp`, or `fake` (tests) |
| `DATAVIV_SMTP_HOST`, `DATAVIV_SMTP_PORT` | –, `587` | mail server |
| `DATAVIV_SMTP_USERNAME`, `DATAVIV_SMTP_PASSWORD` | – | sign-in, if the server needs one |
| `DATAVIV_SMTP_FROM` | – | sender, e.g. `Dataviv AI OS <deadlines@firm.in>` |
| `DATAVIV_SMTP_SECURITY` | `starttls` | `starttls`, `ssl` or `none` |
| `DATAVIV_REMINDER_HOUR` | `8` | hour (India time) from which the day's e-mails go out |
| `DATAVIV_APP_URL` | – | the app's address, for the link in each e-mail |

`platform/docker-compose.yml` passes them to the web service, where the worker runs.

## Data (migration 0015)
All with row-level security by firm: `contract_shares` (one row per contract and person), `saved_views` (page,
filters, shared flag), `clauses` (retired ones kept), `reminder_sends` (one per person per day, sent or failed).
`reminder_firms()` (SECURITY DEFINER) lists the firms with open deadlines, so the worker can visit each firm under its
own row-level security.

## API
- `GET /v1/insights?days=30&matter_id=` — dashboard and team over your matters.
- `GET /v1/admin/insights?days=30` — firm overview; 403 for anyone but a firm admin.
- `POST /v1/contracts/ask` `{question, matter_id?}` → `{answer, sources[], considered, total, model, note, odd_dates[]}`.
- `GET /v1/contracts/{id}/summary.docx` — terms summary.
- `POST /v1/contracts/{id}/shares` `{user_id, note?}` (201) · `DELETE /v1/contracts/{id}/shares/{user_id}`.
  `GET /v1/contracts/{id}` lists the shares for people on the matter. Each contract carries
  `access`: `edit`, `read`, `firm_admin` or `shared`.
- `GET /v1/views?page=deadlines|contracts` · `POST /v1/views` · `PATCH /v1/views/{id}` · `DELETE /v1/views/{id}`.
- `GET /v1/clauses?q=&category=` · `POST /v1/clauses` · `POST /v1/clauses/starter` (409 if the library is not empty) ·
  `PATCH /v1/clauses/{id}` · `DELETE /v1/clauses/{id}` (retires it).
- `POST /v1/drafts/{draft_id}/clause-check` `{playbook_id, side}` → `{rows[], model, ...}`.

## Tests
`backend/tests/test_insights_api.py`, `backend/tests/test_collaboration_api.py` (administrator reads but cannot
change; walls keep the administrator out; sharing; terms summary; saved views; clause library; draft check; reminders
with the fake mail backend), and the updated permission test in `backend/tests/test_contracts_api.py`.
