-- 0016 contract lifecycle: where a contract is between first draft and signature, what kind of contract it is
-- and whose, what happened to it over time, and the history its deadlines keep (gaps A2-A5, B1, B3, B4, C14,
-- C17).

-- -------------------------------------------------------------------------- the contract itself
ALTER TABLE contracts
    -- Before signature a contract is followed through its draft; once signed, its dates say where it stands.
    ADD COLUMN stage text NOT NULL DEFAULT 'signed'
        CHECK (stage IN ('drafting', 'in_review', 'approved', 'out_for_signature', 'signed')),
    ADD COLUMN draft_id uuid REFERENCES drafts(id) ON DELETE SET NULL,
    ADD COLUMN contract_type text
        CHECK (contract_type IN ('nda', 'services', 'employment', 'lease', 'supply', 'licence', 'purchase',
                                 'loan', 'partnership', 'other')),
    ADD COLUMN owner_id uuid REFERENCES users(id),
    ADD COLUMN department text CHECK (department IS NULL OR length(department) BETWEEN 1 AND 100),
    ADD COLUMN counterparty text CHECK (counterparty IS NULL OR length(counterparty) BETWEEN 1 AND 300),
    ADD COLUMN amount numeric(18, 2) CHECK (amount IS NULL OR amount >= 0),
    ADD COLUMN currency text CHECK (currency IS NULL OR currency ~ '^[A-Z]{3}$'),
    ADD COLUMN signed_on date,
    ADD CONSTRAINT ck_contracts_amount_currency CHECK (amount IS NULL OR currency IS NOT NULL);
CREATE UNIQUE INDEX ux_contracts_draft ON contracts (draft_id) WHERE deleted_at IS NULL AND draft_id IS NOT NULL;
CREATE INDEX ix_contracts_owner ON contracts (owner_id) WHERE deleted_at IS NULL;

-- -------------------------------------------------------------------------- what happened to it
-- Signed, renewed, terminated, registered: the closures the team dashboard counts, with who did them.
CREATE TABLE contract_events (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id     uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    matter_id   uuid NOT NULL REFERENCES matters(id) ON DELETE CASCADE,
    contract_id uuid NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('registered', 'stage', 'signed', 'renewed', 'terminated')),
    on_date     date NOT NULL,
    detail      jsonb NOT NULL DEFAULT '{}'::jsonb,
    by_user     uuid REFERENCES users(id),                -- NULL = the system (e.g. a signature came back)
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_contract_events_contract ON contract_events (contract_id, created_at);
CREATE INDEX ix_contract_events_matter ON contract_events (matter_id, kind, created_at);
-- Contracts already on the register get their first entry, so each one's history starts somewhere.
INSERT INTO contract_events (firm_id, matter_id, contract_id, kind, on_date, detail, by_user, created_at)
SELECT firm_id, matter_id, id, 'registered', (created_at AT TIME ZONE 'Asia/Kolkata')::date,
       '{"stage": "signed", "before_history": true}'::jsonb, created_by, created_at
  FROM contracts WHERE deleted_at IS NULL;

-- -------------------------------------------------------------------------- deadlines keep their history
-- One OPEN deadline per contract and kind. A renewal leaves the old, closed rows (and who closed them) in place.
DROP INDEX ux_deadlines_contract_kind;
CREATE UNIQUE INDEX ux_deadlines_contract_kind ON deadlines (contract_id, kind)
    WHERE source = 'contract' AND status = 'open';
CREATE INDEX ix_deadlines_contract ON deadlines (contract_id) WHERE contract_id IS NOT NULL;

-- -------------------------------------------------------------------------- sharing
ALTER TABLE contract_shares
    ADD COLUMN expires_on date,
    ADD COLUMN can_open_document boolean NOT NULL DEFAULT false;

-- -------------------------------------------------------------------------- talking to contracts
-- One question and its answer; a thread is a conversation the asker can carry on.
CREATE TABLE contract_questions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id     uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    thread_id   uuid NOT NULL,
    matter_id   uuid REFERENCES matters(id) ON DELETE CASCADE,
    contract_id uuid REFERENCES contracts(id) ON DELETE CASCADE,
    question    text NOT NULL CHECK (length(question) BETWEEN 1 AND 1000),
    answer      text NOT NULL,
    sources     jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_contract_questions_thread ON contract_questions (thread_id, created_at);
CREATE INDEX ix_contract_questions_user ON contract_questions (user_id, created_at DESC);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['contract_events', 'contract_questions']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (firm_id = app_firm_id()) WITH CHECK (firm_id = app_firm_id())',
            t);
    END LOOP;
END $$;
GRANT SELECT, INSERT ON contract_events, contract_questions TO app_user;
GRANT DELETE ON contract_questions TO app_user;

-- -------------------------------------------------------------------------- reading without being asked
-- Firms with a document to read for dates: a contract's signed copy, or an agreement uploaded lately. The worker
-- (no firm context) asks this, then reads inside each firm's own context.
CREATE OR REPLACE FUNCTION contract_read_firms(since timestamptz)
RETURNS TABLE (firm_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT DISTINCT d.firm_id
    FROM documents d
    LEFT JOIN deadline_scans s ON s.document_id = d.id AND s.version_id = d.current_version_id
    WHERE d.deleted_at IS NULL
      AND d.status IN ('indexed', 'partial')
      AND s.document_id IS NULL
      AND ((d.doc_type = 'agreement' AND d.updated_at >= since)
           OR EXISTS (SELECT 1 FROM contracts c WHERE c.document_id = d.id AND c.deleted_at IS NULL))
$$;
REVOKE ALL ON FUNCTION contract_read_firms(timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION contract_read_firms(timestamptz) TO app_user;
