DROP FUNCTION IF EXISTS contract_read_firms(timestamptz);
DROP TABLE IF EXISTS contract_questions;
ALTER TABLE contract_shares DROP COLUMN IF EXISTS expires_on, DROP COLUMN IF EXISTS can_open_document;
DROP INDEX IF EXISTS ix_deadlines_contract;
DROP INDEX IF EXISTS ux_deadlines_contract_kind;
-- Keep only the latest row per contract and kind before the old one-row rule comes back.
DELETE FROM deadlines d USING deadlines n
    WHERE d.source = 'contract' AND n.source = 'contract' AND d.contract_id = n.contract_id AND d.kind = n.kind
      AND d.created_at < n.created_at;
CREATE UNIQUE INDEX ux_deadlines_contract_kind ON deadlines (contract_id, kind) WHERE source = 'contract';
DROP TABLE IF EXISTS contract_events;
DROP INDEX IF EXISTS ix_contracts_owner;
DROP INDEX IF EXISTS ux_contracts_draft;
ALTER TABLE contracts
    DROP CONSTRAINT IF EXISTS ck_contracts_amount_currency,
    DROP COLUMN IF EXISTS signed_on,
    DROP COLUMN IF EXISTS currency,
    DROP COLUMN IF EXISTS amount,
    DROP COLUMN IF EXISTS counterparty,
    DROP COLUMN IF EXISTS department,
    DROP COLUMN IF EXISTS owner_id,
    DROP COLUMN IF EXISTS contract_type,
    DROP COLUMN IF EXISTS draft_id,
    DROP COLUMN IF EXISTS stage;
