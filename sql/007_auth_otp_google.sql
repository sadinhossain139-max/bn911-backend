-- 007_auth_otp_google.sql
-- Idempotent migration for real Google Sign-In (nullable phone + google_sub identity claim).

ALTER TABLE users
    ALTER COLUMN phone DROP NOT NULL;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS google_sub VARCHAR(128);

CREATE UNIQUE INDEX IF NOT EXISTS ix_users_google_sub
    ON users (google_sub)
    WHERE google_sub IS NOT NULL;
