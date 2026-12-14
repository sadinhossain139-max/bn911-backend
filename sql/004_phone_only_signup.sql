-- ============================================================================
-- BN911 Backend — Phone-Only Signup (Nullable Email & Unique Non-Null Phone)
-- Idempotent migration runnable directly in the Supabase SQL Editor.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 1. Allow users.email to be NULL for phone-only registrations
-- ----------------------------------------------------------------------------
ALTER TABLE users
    ALTER COLUMN email DROP NOT NULL;

UPDATE users
SET email = NULL
WHERE email IS NOT NULL AND BTRIM(email) = '';

-- ----------------------------------------------------------------------------
-- 2. Safely handle any duplicate non-null phone numbers before unique index
-- ----------------------------------------------------------------------------
DO $$
DECLARE
    dup_rec RECORD;
BEGIN
    FOR dup_rec IN
        SELECT id, phone
        FROM (
            SELECT
                id,
                phone,
                ROW_NUMBER() OVER (
                    PARTITION BY phone
                    ORDER BY created_at ASC, id ASC
                ) AS rn
            FROM users
            WHERE phone IS NOT NULL
        ) ranked
        WHERE rn > 1
    LOOP
        UPDATE users
        SET phone = LEFT(dup_rec.phone, 22) || '-dup-' || LEFT(dup_rec.id::text, 4)
        WHERE id = dup_rec.id;
    END LOOP;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS ix_users_phone_unique
    ON users (phone)
    WHERE phone IS NOT NULL;
