DROP FUNCTION IF EXISTS platform_sign_in(text, text, text, uuid, text, text, text);
DROP INDEX IF EXISTS ux_users_platform_id;
ALTER TABLE IF EXISTS users DROP COLUMN IF EXISTS platform_id;
