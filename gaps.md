# Gaps and bugs

Found at `609adc1` (the project as received), 19 December 2026. Order of work: `roadmap.md`.

**Status, 19 December 2026:** every item is fixed except C23, which is addressed with the default kept (see it). Notes say what is left to check where something could not be tried here.
When an item is fixed, mark it **Fixed** with the date. Keep the ID.

**Evidence:** *Probe* = seen happening in a test run (scripts in `context/probes/`) or in the browser.
*Code* = read in the code, not separately run. Paths are under `backend/app/` unless they start elsewhere.

## A. Structural gaps

| ID | Gap | Evidence |
|---|---|---|
| A1 | The Drafting studio writes contracts, but has no co-editing, comments, approval, clause check or signature. Matter drafts have all of those, but no "contract" type and no contract templates. Only copy and paste links the two. | Probe: draft `kind=contract` gives 422. `modules/drafts/schemas.py:7` **Fixed** 19 Dec 2026: Drafts take `kind=contract` with a type and value; six contract templates; a studio document opens in a matter as a draft (`POST /v1/matters/{id}/drafts/from-studio`), with co-editing, comments, approval, clause check and signature. A contract draft is on the register as "drafting" from the start. |
| A2 | A fully signed contract does not reach the register or dashboard until someone presses "Find contracts and dates" in that matter. | Probe: envelope completed, register 0; 1 after the manual scan **Fixed** 19 Dec 2026: A signed envelope marks the contract signed, makes the signed copy its document, and the worker reads it for dates within a minute (`contracts/lifecycle.py`, `autoread.py`). |
| A3 | No lifecycle status (drafting, in review, approved, out for signature, signed). Status is worked out from dates only, so contracts in progress show on no contract dashboard. | Code: `modules/contracts/dates.py:184` **Fixed** 19 Dec 2026: Stage column: drafting, in review, approved, out for signature, signed. A contract linked to a draft follows the draft and its signature. Unsigned contracts show as "Not signed yet" on the register and dashboard. |
| A4 | "Closed" counts deadlines marked done, not contracts signed, renewed or ended. | Code: `modules/insights/service.py:165` **Fixed** 19 Dec 2026: Contract events (registered, signed, renewed, terminated). The dashboard counts contracts signed, renewed and ended, per person; deadlines done are a separate figure. |
| A5 | A contract has no type, owner, department or structured counterparty, and its value is free text. No filter, report or total is possible on these. | Code: `modules/contracts/models.py:12` **Fixed** 19 Dec 2026: Type, owner, department, counterparty, and amount with currency. All of them filter the list and are broken down on the dashboard; types and counterparties are guessed when a document is read. |

## B. Bugs

| ID | Bug | Evidence |
|---|---|---|
| B1 | Recording a renewal reuses the contract's deadline rows and wipes who closed them, so past closures vanish. Needs a migration: `ux_deadlines_contract_kind` allows one row per contract and kind. | Probe: closed 2, then 0. `modules/contracts/sync.py:67` **Fixed** 19 Dec 2026: One open deadline per contract and kind; closed ones are kept. "Record a renewal" closes the old term's dates as done by that person and opens new ones. |
| B2 | If a deadline's assignee is walled off or deactivated, nobody is reminded. It does not fall back to the matter lead. | Probe, both cases. `modules/contracts/reminders.py:157`, `:179` **Fixed** 19 Dec 2026: Assignee walled off, removed or deactivated: the matter's active leads get the reminder. |
| B3 | A termination date in the future removes all the contract's own deadlines and takes it off the 12-month chart. It still shows Active with the old end date. | Probe. `modules/contracts/sync.py:42` **Fixed** 19 Dec 2026: A future termination is the contract's end: it stays live, shows as ending soon, and its end is a deadline and on the 12-month chart. |
| B4 | A notice date already past when the contract is registered is never flagged, so an auto-renewing contract looks fine. | Probe: two notice dates passed, dashboard shows 0 overdue. `modules/contracts/sync.py:52` **Fixed** 19 Dec 2026: A notice date already gone on a running contract is an open, overdue deadline. |
| B5 | Confirming one contract counts as 3 "checked" (the contract and its two deadlines). | Probe. `modules/insights/service.py:205` **Fixed** 19 Dec 2026: A contract confirmed counts once; its own deadlines are not counted again. |
| B6 | Court hearings, filings and non-contract approvals count as contract work. | Probe: 0 contracts, 1 hearing done, closed = 1 **Fixed** 19 Dec 2026: Only contract work counts: deadlines of contracts (and payments, obligations), contract drafts' approvals and contract workflows' approvals. |
| B7 | The on-time rate ignores deadlines that are still overdue. | Probe: 5 overdue, 1 done, rate 100% **Fixed** 19 Dec 2026: On-time rate = done on time / (done + still overdue). |
| B8 | Agreements that mention an order, judgment, petitioner or affidavit near the top are filed as another type and never registered. The screen cannot correct the type. | Probe: 4 of 4 such samples wrong. `modules/vault/classify.py:22` **Fixed** 19 Dec 2026: The classifier prefers agreement signals over court words near the top; a person can correct a document's type, and a corrected type is kept on later readings. |
| B9 | The "contracts end soon" tile opens the whole list, unfiltered. | Probe. `frontend/src/components/ContractsBoard.tsx:104` **Fixed** 19 Dec 2026: The tile opens the list filtered to exactly what it counts (ending soon, or past an automatic renewal). |
| B10 | A contract shared with someone is in their list but not in their dashboard. | Probe **Fixed** 19 Dec 2026: Contracts shared with you are in your dashboard figures. |
| B11 | Reminder e-mails include dates the AI read and nobody checked, without saying so. | Probe **Fixed** 19 Dec 2026: Each unchecked date says "Not checked: read by AI", and the e-mail says how many need checking. |
| B12 | Saving hand edits in the studio overwrites the text: no version, no warning if a colleague saved first. | Code: `modules/studio/service.py:206` **Fixed** 19 Dec 2026: Every save is a version (list, view, restore); a save based on an older version gets 409 with who saved, and the screen offers keep mine / take theirs / view theirs. |
| B13 | mypy reports 1 error with current library versions (`modules/contracts/service.py:198`). Python dependencies are not pinned. | Ran **Fixed** 19 Dec 2026: The mypy error is gone (`contracts/service.py` rewritten). `backend/constraints.txt` pins every package; the Dockerfile and both CI files use it. |
| B14 | **"Summarise" reads only the start of a long contract, with no warning.** The limit is about 9,000 characters. | Probe: 8 of 60 clauses read. `modules/assistant/retrieval.py:156`, `core/config.py:122` **Fixed** 19 Dec 2026: A long document is summarised in parts and combined, up to `assistant_summary_max_parts` (8); beyond that the answer says which pages were read. |

## C. Missing or weak

**Creation and collaboration**
- C1. Every staff member, paralegals included, can read every studio document. Matter walls do not apply. (Probe)
  → **Fixed** 19 Dec 2026: a studio document is private to its author until shared, or belongs to a matter and follows its access rules and walls. Existing ones became private to their authors.
- C2. An existing Word contract cannot be opened as an editable draft. No tracked-changes round trip. (Code)
  → **Fixed** 19 Dec 2026: a .docx (upload, or one in the matter) opens as a new draft, or as the next version of one; export to Word shows the changes since any version as Word tracked changes. Checked by tests; not yet opened in Word itself.
- C3. Drafts are plain text: no tables, bold or automatic clause numbering. (Code)
  → **Fixed** 19 Dec 2026: `**bold**`, numbered clauses (`#.`, `##.`, `###.`) and pipe tables, shown in the preview, the guest page and Word.
- C4. Clients and the other side cannot view, comment or negotiate. They can only receive a signing request. (Code)
  → **Fixed** 19 Dec 2026: a guest link (expiry required, at most 30 days, can be withdrawn) lets a client or the other side read the shared version and comment; their comments show in the draft, marked as external.
- C5. No alerts, in the app or by e-mail, for approval requests, comments, shares or signatures. No comment replies or
  @mentions. Approvals show only as counts. (Code)
  → **Fixed** 19 Dec 2026: a bell with alerts, and e-mail when mail is set up, for approval requests and decisions, comments, replies, @mentions, guest comments, workflow approvals, contract shares and signatures; a "To approve" list.
- C6. One approver per draft request. No approval by value or contract type. (Code)
  → **Fixed** 19 Dec 2026: several approvers per request (any one, or all); firm rules by contract type and value add required approvers. Paralegals and clients never approve.

**Clauses**
- C7. A new firm starts with no playbooks. The two templates cover share purchase and commercial leases only. (Probe)
  → **Fixed** 19 Dec 2026: seven starter playbooks (NDA, services/MSA, employment, supply, software licence, commercial lease, share purchase) are added the first time a firm opens its playbooks; new studio templates for MSA, supply and software licence.
- C8. The clause library works only inside a matter draft, not in the studio or on a contract. (Code)
  → **Fixed** 19 Dec 2026: the clause library and playbook check are in the Drafting studio, and "Check against a playbook" is on a contract's page. `POST /v1/clauses/check` checks any text.
- C9. No clause list on a contract, and no question across contracts such as "which have no liability cap?". Search
  finds passages; review tables answer such questions one matter at a time. (Code)
  → **Fixed** 19 Dec 2026: a contract's page lists its clauses by heading, with links to the passage. Ask reads the contracts' documents, so "which have no liability cap?" is answered per contract, and says when a document was searched and nothing was found.

**Register and dashboard**
- C10. Reading documents for dates is started by hand, per matter. No bulk or Excel import of existing contracts. (Code)
  → **Fixed** 19 Dec 2026: new agreements and signed copies are read for dates without anyone asking; "Read every matter" reads everything unread at once; "Import a register" takes Excel or CSV.
- C11. No OCR service is configured, so scanned contracts are not read. The adapter exists (`modules/vault/ocr.py`). (Code)
  → **Fixed** 19 Dec 2026 (setup needed): an OCR service (Tesseract, English and Hindi, `docker/ocr`) is in both compose files and runs by default on the platform; the document panel says when a scan was not read and offers "Read again".
- C12. Dashboard figures cannot be clicked. No breakdown by client, type, owner or value. (Probe)
  → **Fixed** 19 Dec 2026: every tile, bar and month opens the filtered list; breakdowns by type, owner and client with value.
- C13. Reminder e-mails are off by default in the platform deployment. (Code)
  → **Fixed** 19 Dec 2026: reminders go out as soon as a mail server and sender are set (`DATAVIV_MAIL_BACKEND=auto` in code, `smtp` on the platform).

**Talking to contracts**
- C14. "Ask" reads the register's terms, not the documents, and keeps no conversation. The Assistant reads documents and
  keeps a conversation, but within one matter; it is not linked from a contract and cannot read the register. Agents
  have no register tool either. (Code)
  → **Fixed** 19 Dec 2026: Ask reads the register and the documents, keeps conversations (threads you can reopen), and can be asked about one contract from its page. Agents have a `list_contracts` tool.

**Admin, views and sharing**
- C15. No user management, no removing or changing a matter member, no lifting a wall, no audit log screen. (Probe: no
  such endpoints.) The database already allows deleting members and walls. Firm roles come from a deployment setting.
  → **Fixed** 19 Dec 2026: Admin screen with people (role, switch off), matters and walls (lift a wall, close, reopen) and the audit log (filters, paging, trail check, CSV). Matter leads change and remove members.
- C16. Saved views store only search text and status. No filter by date range, client, owner, type or "shared with me". (Code)
  → **Fixed** 19 Dec 2026: saved views keep every filter: status, stage, type, owner, mine, client, end dates, value, shared with me, not checked; and kind, dates, contracts only and shared for deadlines.
- C17. Sharing is one colleague at a time, read-only, terms only. The recipient cannot open the contract itself. (Probe:
  404.) No expiry date, groups or client sharing.
  → **Fixed** 19 Dec 2026: share with several people at once, until a date, and optionally with the document (`/v1/contracts/{id}/document`). Clients are still not given contracts; they use guest links on drafts.
- C20. A user with the "client" role can be added to a matter and then sees its internal drafts. (Probe)
  → **Fixed** 19 Dec 2026: client users cannot be added to a matter (API and a database trigger), and never act with a matter role.
- C21. A paralegal can be made matter lead, which carries approval rights. The project's own requirements say paralegals
  do not approve. (Probe for the role; approval right read in code)
  → **Fixed** 19 Dec 2026: paralegals and juniors cannot be lead or partner on a matter, and never approve drafts, workflow steps or agent actions.
- C22. A matter cannot be edited or closed, although the database has a status for it. (Probe: 405)
  → **Fixed** 19 Dec 2026: a matter can be edited, closed and reopened. A closed matter is read only (409 with a plain message), and its dates get no reminders.

**Presentation and go-live**
- C18. Model names, AI cost and search scores appear on user screens: `Insights.tsx:433`, `ClausesPanel.tsx:143`,
  `SearchTab.tsx:199`, `ReviewTab.tsx:374`, `WorkflowsTab.tsx:362`, `AgentsTab.tsx:299`; also in tooltips in
  `AssistantTab.tsx:383` and `DraftsTab.tsx:1117`. (Code)
  → **Fixed** 19 Dec 2026: model names, AI cost and search scores are gone from user screens (the Assistant's model picker stays, as a control). Admins see where AI runs on the Admin screen.
- C19. The platform deployment defaults to `DATAVIV_ENV=dev` with simulated signing. (Code)
  → **Fixed** 19 Dec 2026: the platform deployment defaults to `DATAVIV_ENV=prod` and e-signature off; test-mode signing is refused on staging and production.
- C23. The platform default AI is the INSTAVIV API, so contract text leaves the office over the internet. The project's
  own benchmark fails its gate there (14 of 18; `docs/steps/step9-instaviv-llm.md`). Ollama keeps text in the office.
  → **Addressed** 19 Dec 2026, default kept: the firm chose INSTAVIV gpt-oss:20b, so it stays the default. The Admin screen and the platform compose now say where AI runs, that text leaves the office, the benchmark result, and how to switch to Ollama.
- C24. CI is defined for GitHub only (`.github/workflows/ci.yml`) while the repo is on GitLab, with no `.gitlab-ci.yml`.
  The checks probably do not run on push.
  → **Fixed** 19 Dec 2026 (not run yet): `.gitlab-ci.yml` runs ruff, mypy, pytest with Postgres 16, the frontend typecheck, unit tests and build, and a manual browser smoke job.
- C25. No frontend or browser tests in the repo. (Code)
  → **Fixed** 19 Dec 2026: vitest unit tests (18) and a Playwright smoke test (`frontend/e2e`), in both CI files.
- C26. "Ask" and the draft clause check hold a database connection during the AI call, which can take minutes. Several
  users at once could exhaust the pool. Not load-tested. (Code: `modules/contracts/ask.py:147`, `modules/clauses/check.py:135`)
  → **Fixed** 19 Dec 2026: Ask and the clause check read in one short transaction, call the model with no connection held, then save in a second one.
- C27. Live co-editing works with one API process only (ADR-020). (Code)
  → **Fixed** 19 Dec 2026: `DATAVIV_LIVE_RELAY=postgres` relays live edits between API processes (LISTEN/NOTIFY with the edit in a table); off by default for one process.
- C28. The audit hash does not cover the time of the event (`core/audit.py:26`). An open Firm overview adds an audit
  entry every 30 seconds. (Code)
  → **Fixed** 19 Dec 2026: new audit events hash their time too (`hash_version` 2; old ones still verify). The firm overview is recorded once per half hour.
