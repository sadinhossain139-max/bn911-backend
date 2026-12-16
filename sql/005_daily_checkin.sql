-- ============================================================================
-- BN911 Backend — 7-Day Progressive Daily Sign-In & Check-In Rewards
-- Idempotent migration runnable directly in the Supabase SQL Editor.
-- ============================================================================

CREATE TABLE IF NOT EXISTS daily_checkins (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    checkin_date DATE NOT NULL,
    streak_day INTEGER NOT NULL CHECK (streak_day >= 1 AND streak_day <= 7),
    reward_bdt NUMERIC(14, 2) NOT NULL CHECK (reward_bdt >= 0),
    deposit_bdt_at_claim NUMERIC(14, 2) NOT NULL DEFAULT 0.00,
    wager_bdt_at_claim NUMERIC(14, 2) NOT NULL DEFAULT 0.00,
    transaction_id UUID REFERENCES transactions(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_daily_checkins_user_date UNIQUE (user_id, checkin_date)
);

CREATE INDEX IF NOT EXISTS ix_daily_checkins_user_date_desc
    ON daily_checkins (user_id, checkin_date DESC);
