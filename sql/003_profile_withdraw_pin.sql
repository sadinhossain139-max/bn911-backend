-- ============================================================================
-- BN911 Backend — Player Account Number & Withdrawal Password Support
-- Idempotent migration runnable directly in the Supabase SQL Editor.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 1. Alter users: unique 8-digit account_number & withdraw_password_hash
-- ----------------------------------------------------------------------------
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS account_number VARCHAR(16);

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS withdraw_password_hash VARCHAR(255) NULL;

-- ----------------------------------------------------------------------------
-- 2. Backfill missing account_number values with collision-safe 911XXXXX IDs
-- ----------------------------------------------------------------------------
DO $$
DECLARE
    rec RECORD;
    candidate VARCHAR(16);
BEGIN
    FOR rec IN
        SELECT id
        FROM users
        WHERE account_number IS NULL
        ORDER BY created_at ASC, id ASC
    LOOP
        LOOP
            candidate := '911' || LPAD(
                LEAST(99999, FLOOR(10000 + RANDOM() * 90000)::INT)::TEXT,
                5,
                '0'
            );
            EXIT WHEN NOT EXISTS (
                SELECT 1
                FROM users
                WHERE account_number = candidate
            );
        END LOOP;

        UPDATE users
        SET account_number = candidate
        WHERE id = rec.id;
    END LOOP;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS ix_users_account_number
    ON users (account_number);
