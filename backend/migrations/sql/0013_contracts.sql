-- 0013 contract register and deadlines: what each contract says about its term, and every date that matters.
-- Requirements: CTR-01..CTR-08. Decision: ADR-022 (the model proposes dates, a person confirms them).

CREATE TABLE contracts (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id         uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    matter_id       uuid NOT NULL REFERENCES matters(id) ON DELETE CASCADE,
    document_id     uuid REFERENCES documents(id) ON DELETE SET NULL,   -- the Vault copy, if there is one
    title           text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
    parties         text,
    value           text,                                    -- as written, e.g. 'Rs. 2,40,000 per month'
    effective_date  date,
    expiry_date     date,                                    -- last day of the current term
    term            text,                                    -- as written, e.g. 'eleven months'
    renewal         text CHECK (renewal IN ('auto', 'option', 'none')),             -- NULL = not known
    notice_count    integer CHECK (notice_count BETWEEN 1 AND 1000),
    notice_unit     text CHECK (notice_unit IN ('days', 'months')),
    terminated_on   date,
    notes           text,
    evidence        jsonb NOT NULL DEFAULT '{}'::jsonb,      -- per field: quote, passage, pages, checks, edited
    confirmed_by    uuid REFERENCES users(id),               -- NULL = read by the model, not checked yet
    confirmed_at    timestamptz,
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    deleted_at      timestamptz,
    CHECK ((notice_count IS NULL) = (notice_unit IS NULL)),
    CHECK (expiry_date IS NULL OR effective_date IS NULL OR expiry_date >= effective_date)
);
CREATE INDEX ix_contracts_matter ON contracts (matter_id, expiry_date) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX ux_contracts_document ON contracts (document_id) WHERE deleted_at IS NULL;

CREATE TABLE deadlines (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id         uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    matter_id       uuid NOT NULL REFERENCES matters(id) ON DELETE CASCADE,
    contract_id     uuid REFERENCES contracts(id) ON DELETE CASCADE,
    document_id     uuid REFERENCES documents(id) ON DELETE SET NULL,
    kind            text NOT NULL CHECK (kind IN ('expiry', 'renewal_notice', 'payment', 'obligation', 'hearing',
                                                  'filing', 'reply', 'limitation', 'other')),
    title           text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
    due_date        date NOT NULL,
    remind_days     integer NOT NULL DEFAULT 7 CHECK (remind_days BETWEEN 0 AND 365),
    notes           text,
    -- person = typed in; document = found by the model; contract = kept in step with the contract's dates
    source          text NOT NULL CHECK (source IN ('person', 'document', 'contract')),
    status          text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'dismissed')),
    assigned_to     uuid REFERENCES users(id),
    quote           text,
    chunk_id        uuid REFERENCES chunks(id) ON DELETE SET NULL,
    page_from       integer,
    page_to         integer,
    verified        boolean,                                 -- the quoted words are in the passage and state the date
    flag            text,
    confirmed_by    uuid REFERENCES users(id),
    confirmed_at    timestamptz,
    closed_by       uuid REFERENCES users(id),               -- NULL on a dismissed row = the system closed it
    closed_at       timestamptz,
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (source <> 'contract' OR contract_id IS NOT NULL)
);
CREATE INDEX ix_deadlines_matter_due ON deadlines (matter_id, status, due_date);
CREATE INDEX ix_deadlines_document ON deadlines (document_id);
CREATE UNIQUE INDEX ux_deadlines_contract_kind ON deadlines (contract_id, kind) WHERE source = 'contract';

-- Which version of each document has been read for dates, so "read new documents" knows what is left.
CREATE TABLE deadline_scans (
    document_id     uuid PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    firm_id         uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    matter_id       uuid NOT NULL REFERENCES matters(id) ON DELETE CASCADE,
    version_id      uuid,
    status          text NOT NULL CHECK (status IN ('done', 'empty', 'failed')),
    found           integer NOT NULL DEFAULT 0,
    note            text,                                    -- why it failed, or what was left out
    scanned_at      timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_deadline_scans_matter ON deadline_scans (matter_id);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['contracts', 'deadlines', 'deadline_scans']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (firm_id = app_firm_id()) WITH CHECK (firm_id = app_firm_id())',
            t);
    END LOOP;
END $$;

-- No DELETE: contracts are soft-deleted and deadlines are dismissed, so the audit trail keeps its objects.
GRANT SELECT, INSERT, UPDATE ON contracts, deadlines, deadline_scans TO app_user;