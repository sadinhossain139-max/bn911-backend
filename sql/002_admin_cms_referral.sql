-- ============================================================================
-- BN911 Backend — Admin Panel, Payment Channels (bKash/Nagad), CMS & Referral
-- Idempotent migration runnable directly in the Supabase SQL Editor.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 1. Alter users: admin flag & referral tracking
-- ----------------------------------------------------------------------------
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS referral_code VARCHAR(16);

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS referred_by_user_id UUID NULL REFERENCES users(id) ON DELETE SET NULL;

UPDATE users
SET referral_code = 'BN' || UPPER(SUBSTRING(REPLACE(gen_random_uuid()::text, '-', ''), 1, 6))
WHERE referral_code IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_users_referral_code
    ON users (referral_code);

CREATE INDEX IF NOT EXISTS ix_users_referred_by_user_id
    ON users (referred_by_user_id);

-- ----------------------------------------------------------------------------
-- 2. Alter transactions: player MFS sender & TrxID verification fields
-- ----------------------------------------------------------------------------
ALTER TABLE transactions
    ADD COLUMN IF NOT EXISTS sender_account VARCHAR(64) NULL;

ALTER TABLE transactions
    ADD COLUMN IF NOT EXISTS external_trx_id VARCHAR(120) NULL;

CREATE INDEX IF NOT EXISTS ix_transactions_external_trx_id
    ON transactions (external_trx_id);

-- ----------------------------------------------------------------------------
-- 3. payment_channels (Admin-managed bKash & Nagad receiving numbers)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS payment_channels (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    method VARCHAR(20) NOT NULL
        CONSTRAINT ck_payment_channels_method_allowed CHECK (method IN ('bkash', 'nagad')),
    label VARCHAR(80) NOT NULL,
    account_number VARCHAR(32) NOT NULL,
    account_type VARCHAR(20) NOT NULL
        CONSTRAINT ck_payment_channels_account_type CHECK (account_type IN ('personal', 'agent', 'merchant')),
    instruction_bn TEXT NOT NULL,
    min_deposit_bdt NUMERIC(14, 2) NOT NULL DEFAULT 200.00
        CONSTRAINT ck_payment_channels_min_deposit CHECK (min_deposit_bdt >= 100),
    max_deposit_bdt NUMERIC(14, 2) NOT NULL DEFAULT 100000.00,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_payment_channels_max_ge_min CHECK (max_deposit_bdt >= min_deposit_bdt)
);

CREATE INDEX IF NOT EXISTS ix_payment_channels_active_sort
    ON payment_channels (is_active, sort_order);

-- ----------------------------------------------------------------------------
-- 4. site_notices (Startup Notice Board popup CMS)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS site_notices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title VARCHAR(160) NOT NULL,
    body TEXT NOT NULL,
    image_url TEXT NULL,
    badge VARCHAR(48) NULL,
    cta_label VARCHAR(64) NULL,
    cta_href VARCHAR(255) NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_site_notices_active_sort
    ON site_notices (is_active, sort_order, created_at DESC);

-- ----------------------------------------------------------------------------
-- 5. hero_banners (Homepage swipeable image slider)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hero_banners (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title VARCHAR(160) NOT NULL,
    subtitle VARCHAR(255) NULL,
    image_url TEXT NOT NULL,
    cta_href VARCHAR(255) NOT NULL DEFAULT '/promotions',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_hero_banners_active_sort
    ON hero_banners (is_active, sort_order);

-- ----------------------------------------------------------------------------
-- 6. Maintain updated_at automatically on new CMS tables
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION set_updated_at_timestamp()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_payment_channels_updated_at ON payment_channels;
CREATE TRIGGER trg_payment_channels_updated_at
    BEFORE UPDATE ON payment_channels
    FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();

DROP TRIGGER IF EXISTS trg_site_notices_updated_at ON site_notices;
CREATE TRIGGER trg_site_notices_updated_at
    BEFORE UPDATE ON site_notices
    FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();

DROP TRIGGER IF EXISTS trg_hero_banners_updated_at ON hero_banners;
CREATE TRIGGER trg_hero_banners_updated_at
    BEFORE UPDATE ON hero_banners
    FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();
