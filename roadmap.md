# Roadmap: closing gaps.md

Started 19 December 2026 from `609adc1`. **Done 19 December 2026:** all four streams merged, migrations 0016–0019 in order. Each item keeps its gaps.md ID. When an item is done, gaps.md marks it
**Fixed** with the date.

The work runs as four streams. Each stream owns its own files, so they can go ahead side by side and be merged
without clashing. Each stream adds at most one migration, numbered as below.

## Stream 1: Contracts, register and dashboard

Files: `modules/contracts`, `modules/insights`, `ContractsBoard.tsx`, `Insights.tsx`. Migration `0016`.

1. **Lifecycle and data model** (A3, A5). Add a lifecycle stage: drafting, in review, approved, out for signature,
   signed, active, renewed, ended. Add a contract type, an owner, a department, a counterparty, and a value as an
   amount with a currency. The stage moves on its own as the draft and the signature move.
2. **Signed contracts reach the register on their own** (A2). When an envelope is completed, the contract is
   registered and its dates are read, with no manual scan.
3. **Deadline history** (B1, B3, B4). A renewal closes the old deadline rows and opens new ones, so past closures
   stay. A future termination keeps the contract live until that day and adds a "contract ends" deadline. A notice
   date that has already passed when the contract is registered shows as overdue.
4. **Honest team figures** (A4, B5, B6, B7). "Closed" counts contracts signed, renewed or ended. "Checked" counts
   contracts, not their deadline rows. Contract work leaves out hearings and filings. The on-time rate counts
   deadlines that are still overdue as late.
5. **Dashboard** (B9, B10, C12). Every tile and figure opens the filtered list. Shared contracts appear on the
   dashboard. Add breakdowns by client, type, owner and value.
6. **Views and sharing** (C16, C17). Saved views keep every filter: dates, client, owner, type, stage, and
   "shared with me". A share can have an expiry date, can go to several people at once, and lets the recipient
   open the contract document.
7. **Reminders** (B2, B11, C13). Reminders fall back to the matter lead when the assignee is walled off or
   deactivated. E-mails mark dates nobody has checked. Reminders are on by default wherever mail is set up.
8. **Talking to contracts** (C9, C14, C26 for Ask). Each contract shows its clause list. Ask reads the contract
   text as well as the register, keeps a conversation, and can answer "which contracts have no liability cap?".
   The database connection is released during the AI call.
9. **Bulk intake** (C10). Read every matter's documents for dates in one go. Import an Excel register of
   existing contracts.

## Stream 2: Drafting and collaboration

Files: `modules/drafts`, `DraftsTab.tsx`, `LiveEditor.tsx`, a new notifications module. Migration `0017`.

- A1: add a contract draft type and contract templates; open a studio document as a matter draft.
- C2: import a Word file as an editable draft; export changes as tracked changes.
- C3: formatting in drafts (bold, tables, automatic clause numbering) in the view and in Word.
- C4: a guest link that lets a client or the other side read a draft and comment on it, with an expiry date.
- C5: alerts in the app and by e-mail for approval requests, comments, @mentions, shares and signatures; replies
  to comments.
- C6: several approvers per draft; approval rules by contract type and value.
- C27: live co-editing across more than one API process.
- C18: remove model names and AI cost from the drafts screen.

## Stream 3: Studio, clauses, documents and the Assistant

Files: `modules/studio`, `modules/clauses`, `modules/vault`, `modules/assistant`, and their screens. Migration
`0018`.

- B12: studio saves keep versions and warn when a colleague saved first.
- C1: matter walls apply to studio documents; paralegals see only their own matters.
- C7: starter playbooks for a new firm; more contract templates (NDA, services, employment, supply, licence).
- C8: the clause library in the studio.
- C26 (clause check): release the database connection during the AI call.
- B8: better classification of agreements; a person can correct a document's type on screen.
- B14: "Summarise" reads the whole of a long contract in parts, and says when it could not.
- C11: OCR for scanned documents works out of the box where a local OCR engine is installed, and the screen
  says when a document could not be read.
- C18: remove model names, AI cost and search scores from the search, review, workflow, agent, assistant and
  clause screens.

## Stream 4: Admin, security and go-live

Files: `modules/matters`, `core/audit.py`, `core/permissions.py`, a new admin screen, deployment files, CI.
Migration `0019`.

- C15: user management (role, deactivate), matter members (change, remove), lifting a wall, an audit log
  screen.
- C20: clients never see internal drafts or work product.
- C21: paralegals cannot be made matter lead and cannot approve.
- C22: edit and close a matter.
- C28: the audit hash covers the time of the event; the firm overview is audited once per session window, not
  every 30 seconds.
- C19, C23, C13 (deployment): production defaults for the platform deployment; clear settings for keeping AI in
  the office (Ollama); reminders on when mail is set.
- C24: GitLab CI.
- C25: frontend unit tests and a browser smoke test.
- B13: pinned Python dependencies.

## Merge and check

1. Merge each stream's changes into one working tree and renumber the migration chain (0016 to 0019).
2. Run the backend tests, ruff, mypy, the frontend typecheck and build.
3. Apply the migrations to the dev database and walk the main paths in the browser.
4. Mark each item in gaps.md as **Fixed**, or say what is left.

Nothing is committed or pushed until that is asked for.
