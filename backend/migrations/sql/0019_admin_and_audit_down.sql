-- CASCADE also drops the triggers that use these functions.
DROP FUNCTION IF EXISTS matter_member_guard() CASCADE;
DROP FUNCTION IF EXISTS matter_closed_guard() CASCADE;
ALTER TABLE IF EXISTS matters DROP COLUMN IF EXISTS closed_by;
ALTER TABLE IF EXISTS matters DROP COLUMN IF EXISTS closed_at;
DROP INDEX IF EXISTS ix_audit_matter;
DROP INDEX IF EXISTS ix_audit_firm_created;
DROP INDEX IF EXISTS ix_audit_actor_action;
ALTER TABLE IF EXISTS audit_events DROP COLUMN IF EXISTS hash_version;
