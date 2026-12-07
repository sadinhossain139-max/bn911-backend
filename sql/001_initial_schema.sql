-- ============================================================================
-- BN911 Backend — Initial PostgreSQL / Supabase Schema Migration
-- Single currency: BDT (৳) only — all monetary amounts use NUMERIC(14, 2).
-- Idempotent: safe to run directly in the Supabase SQL Editor.
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- ----------------------------------------------------------------------------
-- Enums (idempotent creation)
-- ----------------------------------------------------------------------------
DO $$ BEGIN CREATE TYPE vip_tier_enum AS ENUM ('Bronze', 'Silver', 'Gold', 'Platinum', 'Diamond'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE kyc_status_enum AS ENUM ('unverified', 'pending', 'verified'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE payment_method_enum AS ENUM ('bkash', 'nagad', 'rocket', 'bank', 'card', 'crypto'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE transaction_type_enum AS ENUM ('deposit', 'withdraw', 'bet', 'win', 'bonus', 'rollback'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE transaction_status_enum AS ENUM ('completed', 'pending', 'processing', 'failed'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE game_category_enum AS ENUM ('casino', 'slots', 'live-casino', 'crash', 'sports'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE game_badge_enum AS ENUM ('NEW', 'HOT', 'EXCLUSIVE'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE volatility_enum AS ENUM ('Low', 'Medium', 'High'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE game_session_status_enum AS ENUM ('active', 'expired', 'closed'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE promotion_category_enum AS ENUM ('welcome', 'reload', 'cashback', 'tournament'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE user_promotion_status_enum AS ENUM ('opted_in', 'completed', 'expired', 'forfeited'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE notification_category_enum AS ENUM ('wallet', 'promo', 'system', 'safety'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE TYPE support_ticket_status_enum AS ENUM ('open', 'in_progress', 'resolved', 'closed'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- ----------------------------------------------------------------------------
-- 1. users
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username VARCHAR(32) NOT NULL UNIQUE,
    display_name VARCHAR(120) NOT NULL,
    email VARCHAR(255) NOT NULL UNIQUE,
    phone VARCHAR(32) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    vip_tier vip_tier_enum NOT NULL DEFAULT 'Bronze',
    total_wagered_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00
        CONSTRAINT ck_users_total_wagered_non_negative CHECK (total_wagered_bdt >= 0),
    kyc_status kyc_status_enum NOT NULL DEFAULT 'unverified',
    is_age_verified BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ----------------------------------------------------------------------------
-- 2. wallets (single-currency BDT enforced at DB level)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS wallets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    currency VARCHAR(3) NOT NULL DEFAULT 'BDT'
        CONSTRAINT ck_wallets_currency_bdt_only CHECK (currency = 'BDT'),
    available_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00
        CONSTRAINT ck_wallets_available_non_negative CHECK (available_bdt >= 0),
    bonus_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00
        CONSTRAINT ck_wallets_bonus_non_negative CHECK (bonus_bdt >= 0),
    locked_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00
        CONSTRAINT ck_wallets_locked_non_negative CHECK (locked_bdt >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ----------------------------------------------------------------------------
-- 3. transactions (immutable seamless-wallet ledger with idempotency_key)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS transactions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    type transaction_type_enum NOT NULL,
    method payment_method_enum NULL,
    amount_bdt NUMERIC(14, 2) NOT NULL
        CONSTRAINT ck_transactions_amount_non_negative CHECK (amount_bdt >= 0),
    balance_before_bdt NUMERIC(14, 2) NOT NULL,
    balance_after_bdt NUMERIC(14, 2) NOT NULL,
    status transaction_status_enum NOT NULL DEFAULT 'completed',
    reference VARCHAR(64) NOT NULL UNIQUE,
    idempotency_key VARCHAR(128) NULL UNIQUE,
    provider_round_id VARCHAR(128) NULL,
    game_slug VARCHAR(80) NULL,
    note TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_transactions_user_created_desc
    ON transactions (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_transactions_user_type_status
    ON transactions (user_id, type, status);
CREATE INDEX IF NOT EXISTS ix_transactions_provider_round_id
    ON transactions (provider_round_id);

-- ----------------------------------------------------------------------------
-- 4. games (catalog mapped to SoftAggregator aggregator_game_id)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS games (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug VARCHAR(80) NOT NULL UNIQUE,
    aggregator_game_id VARCHAR(120) NOT NULL UNIQUE,
    title VARCHAR(120) NOT NULL,
    provider_name VARCHAR(80) NOT NULL,
    provider_slug VARCHAR(80) NOT NULL,
    category game_category_enum NOT NULL,
    thumbnail_url TEXT NOT NULL,
    accent_color VARCHAR(16) NOT NULL,
    rtp NUMERIC(5, 2) NOT NULL
        CONSTRAINT ck_games_rtp_range CHECK (rtp > 0 AND rtp <= 100),
    volatility volatility_enum NOT NULL,
    badge game_badge_enum NULL,
    is_featured BOOLEAN NOT NULL DEFAULT FALSE,
    is_popular BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    min_bet_bdt NUMERIC(14, 2) NOT NULL
        CONSTRAINT ck_games_min_bet_non_negative CHECK (min_bet_bdt >= 0),
    max_bet_bdt NUMERIC(14, 2) NOT NULL,
    description TEXT NOT NULL,
    rules_summary TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_games_max_ge_min CHECK (max_bet_bdt >= min_bet_bdt)
);

CREATE INDEX IF NOT EXISTS ix_games_category_active ON games (category, is_active);
CREATE INDEX IF NOT EXISTS ix_games_provider_slug ON games (provider_slug);

-- ----------------------------------------------------------------------------
-- 5. game_sessions
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS game_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_token VARCHAR(128) NOT NULL UNIQUE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    game_id UUID NOT NULL REFERENCES games(id) ON DELETE RESTRICT,
    aggregator_session_id VARCHAR(128) NULL,
    launch_url TEXT NOT NULL,
    status game_session_status_enum NOT NULL DEFAULT 'active',
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_game_sessions_user_status ON game_sessions (user_id, status);

-- ----------------------------------------------------------------------------
-- 6. responsible_gaming_settings
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS responsible_gaming_settings (
    user_id UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    daily_deposit_limit_bdt NUMERIC(14, 2) NULL
        CONSTRAINT ck_rg_daily_deposit_min CHECK (daily_deposit_limit_bdt IS NULL OR daily_deposit_limit_bdt >= 500),
    weekly_loss_limit_bdt NUMERIC(14, 2) NULL
        CONSTRAINT ck_rg_weekly_loss_min CHECK (weekly_loss_limit_bdt IS NULL OR weekly_loss_limit_bdt >= 500),
    daily_wager_limit_bdt NUMERIC(14, 2) NULL
        CONSTRAINT ck_rg_daily_wager_min CHECK (daily_wager_limit_bdt IS NULL OR daily_wager_limit_bdt >= 500),
    pending_limit_changes JSONB NULL,
    session_reminder_minutes INTEGER NOT NULL DEFAULT 60
        CONSTRAINT ck_rg_session_reminder_range CHECK (session_reminder_minutes >= 15 AND session_reminder_minutes <= 240),
    cooling_off_until TIMESTAMPTZ NULL,
    self_excluded_until TIMESTAMPTZ NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ----------------------------------------------------------------------------
-- 7. promotions & user_promotions
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS promotions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug VARCHAR(80) NOT NULL UNIQUE,
    title VARCHAR(160) NOT NULL,
    category promotion_category_enum NOT NULL,
    badge VARCHAR(32) NULL,
    headline_amount VARCHAR(80) NOT NULL,
    summary TEXT NOT NULL,
    wagering_requirement VARCHAR(32) NOT NULL,
    min_deposit_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00
        CONSTRAINT ck_promotions_min_deposit_non_negative CHECK (min_deposit_bdt >= 0),
    expires_at TIMESTAMPTZ NOT NULL,
    terms JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_promotions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    promotion_id UUID NOT NULL REFERENCES promotions(id) ON DELETE CASCADE,
    status user_promotion_status_enum NOT NULL DEFAULT 'opted_in',
    bonus_awarded_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00
        CONSTRAINT ck_user_promos_bonus_non_negative CHECK (bonus_awarded_bdt >= 0),
    wagered_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00
        CONSTRAINT ck_user_promos_wagered_non_negative CHECK (wagered_bdt >= 0),
    wagering_target_bdt NUMERIC(14, 2) NOT NULL DEFAULT 0.00
        CONSTRAINT ck_user_promos_target_non_negative CHECK (wagering_target_bdt >= 0),
    opted_in_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ NULL,
    CONSTRAINT uq_user_promotions_user_promo UNIQUE (user_id, promotion_id)
);

-- ----------------------------------------------------------------------------
-- 8. vip_tiers
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS vip_tiers (
    name vip_tier_enum PRIMARY KEY,
    rank_order INTEGER NOT NULL UNIQUE,
    min_wager_bdt NUMERIC(14, 2) NOT NULL
        CONSTRAINT ck_vip_tiers_min_wager_non_negative CHECK (min_wager_bdt >= 0),
    cashback_percent NUMERIC(5, 2) NOT NULL
        CONSTRAINT ck_vip_tiers_cashback_range CHECK (cashback_percent >= 0 AND cashback_percent <= 100),
    weekly_bonus_bdt NUMERIC(14, 2) NOT NULL,
    daily_withdraw_limit_bdt NUMERIC(14, 2) NOT NULL,
    dedicated_host BOOLEAN NOT NULL DEFAULT FALSE,
    birthday_gift_bdt NUMERIC(14, 2) NOT NULL,
    perks JSONB NOT NULL DEFAULT '[]'::jsonb
);

-- ----------------------------------------------------------------------------
-- 9. crash_rounds
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS crash_rounds (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    round_number BIGINT NOT NULL UNIQUE,
    multiplier NUMERIC(10, 2) NOT NULL
        CONSTRAINT ck_crash_rounds_multiplier_ge_1 CHECK (multiplier >= 1.00),
    provider_round_id VARCHAR(128) NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ----------------------------------------------------------------------------
-- 10. notifications & support_tickets
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS notifications (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title VARCHAR(160) NOT NULL,
    message TEXT NOT NULL,
    category notification_category_enum NOT NULL DEFAULT 'system',
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_notifications_user_created ON notifications (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS support_tickets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_code VARCHAR(32) NOT NULL UNIQUE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    topic VARCHAR(80) NOT NULL,
    message TEXT NOT NULL,
    status support_ticket_status_enum NOT NULL DEFAULT 'open',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_support_tickets_user_created ON support_tickets (user_id, created_at DESC);

-- ----------------------------------------------------------------------------
-- Trigger to maintain updated_at columns automatically
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION set_updated_at_timestamp()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_users_updated_at ON users;
CREATE TRIGGER trg_users_updated_at BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();

DROP TRIGGER IF EXISTS trg_wallets_updated_at ON wallets;
CREATE TRIGGER trg_wallets_updated_at BEFORE UPDATE ON wallets FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();

DROP TRIGGER IF EXISTS trg_rg_updated_at ON responsible_gaming_settings;
CREATE TRIGGER trg_rg_updated_at BEFORE UPDATE ON responsible_gaming_settings FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();

DROP TRIGGER IF EXISTS trg_support_tickets_updated_at ON support_tickets;
CREATE TRIGGER trg_support_tickets_updated_at BEFORE UPDATE ON support_tickets FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();
