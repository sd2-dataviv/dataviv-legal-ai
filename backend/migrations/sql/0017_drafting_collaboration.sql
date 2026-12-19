-- 0017 drafting and collaboration (gaps A1, C2-C6, C27): contracts as matter drafts, several approvers per
-- request and firm approval rules, comment replies and @mentions, guest links for people outside the firm,
-- in-app and e-mail notifications, and the relay of live edits between API processes.
-- Depends only on migrations up to 0015.

-- ------------------------------------------------------------------ contracts are drafts (A1, C6)
-- A contract draft carries its type and value, which decide the firm approval rules that apply to it.
ALTER TABLE drafts DROP CONSTRAINT IF EXISTS drafts_kind_check;
ALTER TABLE drafts ADD CONSTRAINT drafts_kind_check
    CHECK (kind IN ('notice', 'reply', 'email', 'memo', 'contract', 'other'));
ALTER TABLE drafts
    ADD COLUMN contract_type  text CHECK (contract_type IS NULL OR length(contract_type) BETWEEN 1 AND 60),
    ADD COLUMN contract_value numeric(18, 2) CHECK (contract_value IS NULL OR contract_value >= 0),
    ADD COLUMN template       text,                               -- contract template it started from
    ADD COLUMN origin         jsonb NOT NULL DEFAULT '{}'::jsonb; -- studio document or Word file it came from

-- ------------------------------------------------------------------ several approvers per request (C6)
-- draft_reviews.reviewer_id stays: it is the first approver, so older readers keep working.
ALTER TABLE draft_reviews
    ADD COLUMN mode   text NOT NULL DEFAULT 'any' CHECK (mode IN ('any', 'all')),
    -- [{key, label, mode}]: who must approve. "chosen" is the author's pick; other keys are firm rules.
    ADD COLUMN groups jsonb NOT NULL DEFAULT '[]'::jsonb;

CREATE TABLE draft_review_approvers (
    review_id    uuid NOT NULL REFERENCES draft_reviews(id) ON DELETE CASCADE,
    user_id      uuid NOT NULL REFERENCES users(id),
    firm_id      uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    matter_id    uuid NOT NULL REFERENCES matters(id) ON DELETE CASCADE,
    draft_id     uuid NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    groups       text[] NOT NULL DEFAULT '{}',   -- the groups of draft_reviews.groups this person counts for
    status       text NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'approved', 'changes_requested', 'not_needed', 'withdrawn')),
    note         text CHECK (note IS NULL OR length(note) <= 2000),
    decided_at   timestamptz,
    PRIMARY KEY (review_id, user_id)
);
CREATE INDEX ix_draft_review_approvers_user ON draft_review_approvers (user_id) WHERE status = 'pending';

-- Requests made before this migration had one approver: they become that approver's row, in the "chosen" group,
-- so a request still waiting can be decided as before.
INSERT INTO draft_review_approvers (review_id, user_id, firm_id, matter_id, draft_id, groups, status, note, decided_at)
SELECT r.id, r.reviewer_id, r.firm_id, r.matter_id, r.draft_id, ARRAY['chosen'],
       CASE r.status WHEN 'pending' THEN 'pending' WHEN 'approved' THEN 'approved'
                     WHEN 'changes_requested' THEN 'changes_requested' ELSE 'withdrawn' END,
       r.decision_note, r.decided_at
  FROM draft_reviews r;
UPDATE draft_reviews SET groups = '[{"key": "chosen", "label": "Chosen by the author", "mode": "any"}]'::jsonb;

-- Firm rules: a contract draft of this type and/or at least this value needs these approvers.
CREATE TABLE approval_rules (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id         uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    name            text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    contract_type   text CHECK (contract_type IS NULL OR length(contract_type) BETWEEN 1 AND 60),  -- NULL: any
    min_value       numeric(18, 2) CHECK (min_value IS NULL OR min_value >= 0),                    -- NULL: any
    approver_roles  text[] NOT NULL DEFAULT '{}' CHECK (approver_roles <@ ARRAY['lead', 'partner']::text[]),
    approver_ids    uuid[] NOT NULL DEFAULT '{}',
    mode            text NOT NULL DEFAULT 'any' CHECK (mode IN ('any', 'all')),
    active          boolean NOT NULL DEFAULT true,
    created_by      uuid NOT NULL REFERENCES users(id),
    updated_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (cardinality(approver_roles) + cardinality(approver_ids) > 0)
);
CREATE INDEX ix_approval_rules_firm ON approval_rules (firm_id) WHERE active;

-- ------------------------------------------------------------------ guest links (C4)
-- Someone outside the firm opens one version of a draft, read only, and may comment. Only a hash of the
-- token is stored; the link itself is shown once, to the lawyer who makes it.
CREATE TABLE draft_guest_links (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id      uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    matter_id    uuid NOT NULL REFERENCES matters(id) ON DELETE CASCADE,
    draft_id     uuid NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    token_hash   text NOT NULL UNIQUE CHECK (length(token_hash) = 64),
    label        text NOT NULL CHECK (length(label) BETWEEN 1 AND 200),  -- who it is for
    version_no   integer NOT NULL,                                       -- the version they see
    can_comment  boolean NOT NULL DEFAULT false,
    expires_at   timestamptz NOT NULL,
    revoked_at   timestamptz,
    revoked_by   uuid REFERENCES users(id),
    views        integer NOT NULL DEFAULT 0,
    last_seen_at timestamptz,
    created_by   uuid NOT NULL REFERENCES users(id),
    created_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (expires_at <= created_at + interval '31 days')
);
CREATE INDEX ix_draft_guest_links_draft ON draft_guest_links (draft_id);

-- ------------------------------------------------------------------ comment replies, mentions, outside comments (C4, C5)
ALTER TABLE draft_comments ALTER COLUMN author_id DROP NOT NULL;
ALTER TABLE draft_comments
    ADD COLUMN parent_id     uuid REFERENCES draft_comments(id) ON DELETE CASCADE,
    ADD COLUMN mentions      uuid[] NOT NULL DEFAULT '{}',
    ADD COLUMN guest_link_id uuid REFERENCES draft_guest_links(id),
    ADD COLUMN guest_name    text CHECK (guest_name IS NULL OR length(guest_name) BETWEEN 1 AND 100),
    ADD CONSTRAINT draft_comments_has_author
        CHECK ((author_id IS NOT NULL) <> (guest_link_id IS NOT NULL AND guest_name IS NOT NULL));
CREATE INDEX ix_draft_comments_parent ON draft_comments (parent_id) WHERE parent_id IS NOT NULL;

-- ------------------------------------------------------------------ notifications (C5)
CREATE TABLE notifications (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id         uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind            text NOT NULL CHECK (length(kind) BETWEEN 1 AND 60),
    title           text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
    body            text CHECK (body IS NULL OR length(body) <= 4000),
    link            text CHECK (link IS NULL OR length(link) <= 500),   -- a console path, e.g. /matters/…/drafts/…
    read_at         timestamptz,
    -- e-mail copy: none (not wanted, or mail is off), pending, sending (claimed by a sender), sent, failed
    email_status    text NOT NULL DEFAULT 'none'
                    CHECK (email_status IN ('none', 'pending', 'sending', 'sent', 'failed')),
    email_attempts  integer NOT NULL DEFAULT 0,
    email_error     text,
    emailed_at      timestamptz,
    created_at      timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_notifications_user ON notifications (user_id, created_at DESC);
CREATE INDEX ix_notifications_unread ON notifications (user_id) WHERE read_at IS NULL;
CREATE INDEX ix_notifications_mail ON notifications (created_at) WHERE email_status IN ('pending', 'sending');

-- ------------------------------------------------------------------ live edits between API processes (C27)
-- Each process that changes a live draft writes the Yjs update here and sends a small NOTIFY on the
-- "dataviv_live" channel; the others read the row and apply it. Rows are pruned after a few minutes.
CREATE TABLE draft_live_updates (
    id            bigserial PRIMARY KEY,
    firm_id       uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    draft_id      uuid NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    origin        uuid NOT NULL,                 -- the API process that wrote it (it skips its own)
    kind          text NOT NULL CHECK (kind IN ('update', 'awareness', 'event')),
    payload       bytea NOT NULL,
    contributors  uuid[] NOT NULL DEFAULT '{}',
    created_at    timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_draft_live_updates_draft ON draft_live_updates (draft_id, id);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['draft_review_approvers', 'approval_rules', 'draft_guest_links', 'notifications',
                             'draft_live_updates']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (firm_id = app_firm_id()) WITH CHECK (firm_id = app_firm_id())',
            t);
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE ON draft_review_approvers, draft_guest_links, notifications TO app_user;
GRANT SELECT, INSERT, UPDATE, DELETE ON approval_rules TO app_user;
GRANT SELECT, INSERT, DELETE ON draft_live_updates TO app_user;
GRANT USAGE ON SEQUENCE draft_live_updates_id_seq TO app_user;

-- A guest has no firm context, so RLS hides every link from them. This returns only the link and its firm for
-- a token hash; the request then runs in an ordinary firm-scoped transaction (the pattern of esign_request_firm).
CREATE OR REPLACE FUNCTION guest_link_firm(p_token_hash text)
RETURNS TABLE (link_id uuid, firm_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT l.id, l.firm_id FROM draft_guest_links l WHERE l.token_hash = p_token_hash
$$;

-- The notification mailer has no firm context either: the firms with e-mails waiting to go out.
CREATE OR REPLACE FUNCTION notification_mail_firms()
RETURNS TABLE (firm_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT DISTINCT n.firm_id FROM notifications n WHERE n.email_status IN ('pending', 'sending')
$$;

REVOKE ALL ON FUNCTION guest_link_firm(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION notification_mail_firms() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION guest_link_firm(text) TO app_user;
GRANT EXECUTE ON FUNCTION notification_mail_firms() TO app_user;
