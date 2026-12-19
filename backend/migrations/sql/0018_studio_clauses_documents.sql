-- 0018 studio, clauses and documents (gap list B8, B12, C1):
--   * studio documents may belong to a matter and then follow its access rules (members, walls); a document
--     without a matter is seen by its owner and the people the owner shares it with
--   * every save of hand edits keeps a version, and a save names the version it started from (409 if stale)
--   * a person can correct a Vault document's type; re-classification never overwrites a corrected type

-- ---------------------------------------------------------------- studio documents: matter, owner, edits
ALTER TABLE studio_documents
    ADD COLUMN matter_id    uuid REFERENCES matters(id) ON DELETE CASCADE,
    ADD COLUMN owner_id     uuid REFERENCES users(id),
    ADD COLUMN edit_version integer NOT NULL DEFAULT 1 CHECK (edit_version >= 1),
    ADD COLUMN edited_by    uuid REFERENCES users(id),
    ADD COLUMN edited_at    timestamptz;

-- The owner of a family is the author of its first version; every revision carries it (and the matter).
UPDATE studio_documents d
   SET owner_id = COALESCE((SELECT r.created_by FROM studio_documents r WHERE r.id = d.root_id), d.created_by);
ALTER TABLE studio_documents ALTER COLUMN owner_id SET NOT NULL;

CREATE INDEX ix_studio_documents_matter ON studio_documents (matter_id) WHERE matter_id IS NOT NULL;
CREATE INDEX ix_studio_documents_owner ON studio_documents (owner_id);

-- People the owner shares a document (all its versions) with. Only for documents without a matter:
-- a matter's documents follow the matter's membership.
CREATE TABLE studio_document_shares (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id     uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    family_id   uuid NOT NULL REFERENCES studio_documents(id) ON DELETE CASCADE,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    access      text NOT NULL DEFAULT 'edit' CHECK (access IN ('view', 'edit')),
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (family_id, user_id)
);
CREATE INDEX ix_studio_document_shares_user ON studio_document_shares (user_id);

-- Every saved state of a version's text: what was written, each hand edit, each restore. Append-only.
CREATE TABLE studio_document_saves (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id      uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    document_id  uuid NOT NULL REFERENCES studio_documents(id) ON DELETE CASCADE,
    version_no   integer NOT NULL CHECK (version_no >= 1),
    title        text NOT NULL,
    content      text NOT NULL,
    note         text NOT NULL DEFAULT '',
    saved_by     uuid NOT NULL REFERENCES users(id),
    saved_at     timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (document_id, version_no)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['studio_document_shares', 'studio_document_saves']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (firm_id = app_firm_id()) WITH CHECK (firm_id = app_firm_id())',
            t);
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON studio_document_shares TO app_user;
GRANT SELECT, INSERT ON studio_document_saves TO app_user;   -- saved versions are never changed

-- ---------------------------------------------------------------- documents: corrected type
ALTER TABLE documents
    ADD COLUMN doc_type_source text NOT NULL DEFAULT 'auto' CHECK (doc_type_source IN ('auto', 'manual')),
    ADD COLUMN doc_type_set_by uuid REFERENCES users(id),
    ADD COLUMN doc_type_set_at timestamptz;
