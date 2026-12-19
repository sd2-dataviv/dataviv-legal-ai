-- Undo 0017. Safe to run on a database where 0017 (or anything after 0003) was never applied.
DROP FUNCTION IF EXISTS notification_mail_firms();
DROP FUNCTION IF EXISTS guest_link_firm(text);
DROP TABLE IF EXISTS draft_live_updates CASCADE;
DROP TABLE IF EXISTS notifications CASCADE;
DROP TABLE IF EXISTS draft_review_approvers CASCADE;
DROP TABLE IF EXISTS approval_rules CASCADE;

DO $$
BEGIN
    IF to_regclass('public.draft_comments') IS NOT NULL THEN
        DELETE FROM draft_comments WHERE author_id IS NULL;  -- comments from outside the firm
        ALTER TABLE draft_comments DROP CONSTRAINT IF EXISTS draft_comments_has_author;
        ALTER TABLE draft_comments DROP COLUMN IF EXISTS guest_name;
        ALTER TABLE draft_comments DROP COLUMN IF EXISTS guest_link_id;
        ALTER TABLE draft_comments DROP COLUMN IF EXISTS mentions;
        ALTER TABLE draft_comments DROP COLUMN IF EXISTS parent_id;
        ALTER TABLE draft_comments ALTER COLUMN author_id SET NOT NULL;
    END IF;
    IF to_regclass('public.draft_reviews') IS NOT NULL THEN
        ALTER TABLE draft_reviews DROP COLUMN IF EXISTS groups;
        ALTER TABLE draft_reviews DROP COLUMN IF EXISTS mode;
    END IF;
    IF to_regclass('public.drafts') IS NOT NULL THEN
        ALTER TABLE drafts DROP CONSTRAINT IF EXISTS drafts_kind_check;
        UPDATE drafts SET kind = 'other' WHERE kind = 'contract';
        ALTER TABLE drafts ADD CONSTRAINT drafts_kind_check
            CHECK (kind IN ('notice', 'reply', 'email', 'memo', 'other'));
        ALTER TABLE drafts DROP COLUMN IF EXISTS origin;
        ALTER TABLE drafts DROP COLUMN IF EXISTS template;
        ALTER TABLE drafts DROP COLUMN IF EXISTS contract_value;
        ALTER TABLE drafts DROP COLUMN IF EXISTS contract_type;
    END IF;
END $$;

DROP TABLE IF EXISTS draft_guest_links CASCADE;
