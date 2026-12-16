-- ============================================================================
-- BN911 Backend — Member Suite, Bound E-Wallets, Security Center & Daily Rebate
-- Idempotent migration runnable directly in the Supabase SQL Editor.
-- ============================================================================

ALTER TABLE users ADD COLUMN IF NOT EXISTS withdrawer_name VARCHAR(120);
ALTER TABLE users ADD COLUMN IF NOT EXISTS facebook_id VARCHAR(120);
ALTER TABLE users ADD COLUMN IF NOT EXISTS google_account VARCHAR(120);
ALTER TABLE users ADD COLUMN IF NOT EXISTS whatsapp_number VARCHAR(32);
ALTER TABLE users ADD COLUMN IF NOT EXISTS phone_verified BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS user_ewallets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    method VARCHAR(16) NOT NULL CHECK (method IN ('bkash', 'nagad')),
    account_number VARCHAR(32) NOT NULL,
    account_name VARCHAR(120) NOT NULL,
    is_default BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_user_ewallets_user_method_number UNIQUE (user_id, method, account_number)
);

CREATE INDEX IF NOT EXISTS ix_user_ewallets_user_method
    ON user_ewallets (user_id, method);

CREATE TABLE IF NOT EXISTS rebate_claims (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    rebate_date DATE NOT NULL,
    slot_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00,
    live_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00,
    sports_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00,
    poker_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00,
    fish_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00,
    total_bdt NUMERIC(14, 2) NOT NULL CHECK (total_bdt >= 0),
    transaction_id UUID REFERENCES transactions(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_rebate_claims_user_date
    ON rebate_claims (user_id, rebate_date DESC);
