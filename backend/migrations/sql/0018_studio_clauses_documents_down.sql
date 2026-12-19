ALTER TABLE IF EXISTS documents
    DROP COLUMN IF EXISTS doc_type_set_at,
    DROP COLUMN IF EXISTS doc_type_set_by,
    DROP COLUMN IF EXISTS doc_type_source;
DROP TABLE IF EXISTS studio_document_saves CASCADE;
DROP TABLE IF EXISTS studio_document_shares CASCADE;
DROP INDEX IF EXISTS ix_studio_documents_owner;
DROP INDEX IF EXISTS ix_studio_documents_matter;
ALTER TABLE IF EXISTS studio_documents
    DROP COLUMN IF EXISTS edited_at,
    DROP COLUMN IF EXISTS edited_by,
    DROP COLUMN IF EXISTS edit_version,
    DROP COLUMN IF EXISTS owner_id,
    DROP COLUMN IF EXISTS matter_id;
