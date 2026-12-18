-- 0015 contract collaboration (Step 10): one contract shared with someone off its matter, saved and shared views
-- of the register, the firm's clause library, and a record of the daily reminder e-mails.

-- A contract shown, read-only, to a colleague who is not on its matter. They see its terms and deadlines,
-- never the matter's documents. Ethical walls still win: the app refuses to share with a walled person.
CREATE TABLE contract_shares (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id     uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    contract_id uuid NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    matter_id   uuid NOT NULL REFERENCES matters(id) ON DELETE CASCADE,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    note        text CHECK (note IS NULL OR length(note) <= 1000),
    shared_by   uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (contract_id, user_id)
);
CREATE INDEX ix_contract_shares_user ON contract_shares (user_id);

-- A named set of filters on the Deadlines or Contracts list. Shared views are offered to the whole firm.
CREATE TABLE saved_views (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id     uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    owner_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    page        text NOT NULL CHECK (page IN ('deadlines', 'contracts')),
    filters     jsonb NOT NULL DEFAULT '{}'::jsonb,
    shared      boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at  timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_saved_views_owner ON saved_views (owner_id);

-- The firm's standard clauses, to insert into drafts. Guidance says when to use one and what to watch for.
CREATE TABLE clauses (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id     uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    title       text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    category    text NOT NULL CHECK (length(category) BETWEEN 1 AND 60),
    body        text NOT NULL CHECK (length(body) BETWEEN 1 AND 20000),
    guidance    text CHECK (guidance IS NULL OR length(guidance) <= 5000),
    created_by  uuid NOT NULL REFERENCES users(id),
    updated_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    deleted_at  timestamptz
);
CREATE INDEX ix_clauses_firm ON clauses (firm_id, category, title) WHERE deleted_at IS NULL;

-- One reminder e-mail per person per day at most.
CREATE TABLE reminder_sends (
    firm_id     uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    sent_on     date NOT NULL,
    deadlines   integer NOT NULL,
    status      text NOT NULL CHECK (status IN ('sent', 'failed')),
    error       text,
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (user_id, sent_on)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['contract_shares', 'saved_views', 'clauses', 'reminder_sends']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (firm_id = app_firm_id()) WITH CHECK (firm_id = app_firm_id())',
            t);
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON contract_shares, saved_views TO app_user;
GRANT SELECT, INSERT, UPDATE ON clauses, reminder_sends TO app_user;   -- clauses are soft-deleted

-- The reminder sweep has no firm context, so RLS hides every deadline from it. This returns only the firms
-- with open deadlines; the work then happens in an ordinary firm-scoped transaction (as claim_next_job).
CREATE OR REPLACE FUNCTION reminder_firms()
RETURNS TABLE (firm_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT DISTINCT d.firm_id FROM deadlines d WHERE d.status = 'open'
$$;
REVOKE ALL ON FUNCTION reminder_firms() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION reminder_firms() TO app_user;
