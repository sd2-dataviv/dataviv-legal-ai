-- 0019 admin and audit: who may sit on a matter, closed matters, and an audit hash that covers the time.
-- Gaps C15, C20, C21, C22, C28. Depends only on migrations up to 0015.

-- ---------------------------------------------------------------- audit trail
-- Version 1 hashes (every event before this migration) cover the event without its time. Version 2 adds
-- created_at to the hashed payload, so moving an event in time breaks the chain too. verify_chain reads the
-- version of each event, so old chains still verify. The default stays 1: anything that inserts an event
-- without going through app/core/audit.py keeps the old meaning.
ALTER TABLE audit_events ADD COLUMN hash_version smallint NOT NULL DEFAULT 1 CHECK (hash_version IN (1, 2));

-- The audit log screen filters by person, action and date; repeated views are looked up by person and action.
CREATE INDEX ix_audit_actor_action ON audit_events (firm_id, actor_id, action, created_at DESC);
CREATE INDEX ix_audit_firm_created ON audit_events (firm_id, created_at DESC);
CREATE INDEX ix_audit_matter ON audit_events (firm_id, matter_id, id) WHERE matter_id IS NOT NULL;

-- ---------------------------------------------------------------- closed matters
-- status already exists (open | on_hold | closed). Record who closed a matter and when.
ALTER TABLE matters ADD COLUMN closed_at timestamptz;
ALTER TABLE matters ADD COLUMN closed_by uuid REFERENCES users(id);

-- A closed matter is read only. The API checks first (app/core/permissions.py: require_matter_open) and says so
-- in plain words; these triggers are the backstop for every module that adds work to a matter. The API maps
-- SQLSTATE DV409 to a 409 with this message.
CREATE OR REPLACE FUNCTION matter_closed_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.matter_id IS NOT NULL
       AND EXISTS (SELECT 1 FROM matters m WHERE m.id = NEW.matter_id AND m.status = 'closed') THEN
        RAISE EXCEPTION 'This matter is closed. Ask the matter lead to reopen it before adding or changing work.'
            USING ERRCODE = 'DV409';
    END IF;
    RETURN NEW;
END
$$;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['documents', 'document_versions', 'drafts', 'draft_versions', 'review_tables',
                             'workflow_runs', 'agent_runs', 'contracts', 'deadlines']
    LOOP
        EXECUTE format(
            'CREATE TRIGGER %I BEFORE INSERT ON %I FOR EACH ROW EXECUTE FUNCTION matter_closed_guard()',
            t || '_matter_open', t);
    END LOOP;
END $$;

-- ---------------------------------------------------------------- who may sit on a matter
-- C20: people with the firm role "client" are never matter members (they would see internal drafts).
-- C21: lead and partner on a matter approve work; juniors and paralegals do not approve (SRS section 2).
CREATE OR REPLACE FUNCTION matter_member_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    firm_role text;
BEGIN
    SELECT u.role INTO firm_role FROM users u WHERE u.id = NEW.user_id;
    IF firm_role = 'client' THEN
        RAISE EXCEPTION 'A client cannot be a member of a matter: members see internal drafts and notes.'
            USING ERRCODE = 'DV422';
    END IF;
    IF firm_role IN ('junior', 'paralegal') AND NEW.matter_role IN ('lead', 'partner') THEN
        RAISE EXCEPTION 'A % cannot be lead or partner on a matter, because those roles approve work.', firm_role
            USING ERRCODE = 'DV422';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER matter_members_guard BEFORE INSERT OR UPDATE OF user_id, matter_role ON matter_members
    FOR EACH ROW EXECUTE FUNCTION matter_member_guard();

GRANT EXECUTE ON FUNCTION matter_closed_guard() TO app_user;
GRANT EXECUTE ON FUNCTION matter_member_guard() TO app_user;
