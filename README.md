# BN911 Backend — FastAPI + PostgreSQL (Supabase) + Redis + SoftAggregator

Authoritative single-currency **BDT (`৳`)** seamless-wallet backend powering the BN911 Next.js 14 frontend.

## 1. Architecture Overview

- **Framework:** FastAPI (async) + Pydantic v2 (`camelCase` API contracts aligned 1:1 with `/home/antigravity/bn911/src/lib/types.ts`).
- **Database (PostgreSQL / Supabase):** Async SQLAlchemy 2.0 (`asyncpg`) with automatic Supabase PgBouncer support (`statement_cache_size=0`, `NullPool`), UUID PKs, explicit FKs, composite ledger indexes, and strict `NUMERIC(14, 2)` + Python `Decimal` money math everywhere (zero floats for money).
- **Redis (`redis.asyncio`):** Low-latency balance mirror (`bn911:balance:{user_id}`), short-lived game sessions (`bn911:session:{token}`), JWT revocation (`bn911:jwt:revoked:{jti}`), login rate limiting, provider/VIP/lobby caches, progressive jackpot pool, and live Crash Arena feeds (with dev-only in-memory fallback when `REDIS_URL` is unset in non-production).
- **SoftAggregator Seamless-Wallet Adapter (`app/integrations/softaggregator/`):**
  - Outbound: single JSON POST contract (`https://api.softaggregator.com/api/v1`) for `getGameList`, `getProviderList`, `createPlayer`, `getGame`, and `getGameDemo`.
  - Inbound: `GET /api/v1/callbacks/softaggregator` handling `balance`, `debit`, `credit`, `bonus_fs`, unknown `type`, and `rb=1` rollbacks in integer minor units (`paisa`, 100 paisa = ৳1.00) with `md5(timestamp + salt_key)` verification, 30s replay window, optional IP allowlist, and optional `X-Signature` HMAC-SHA256 verification.
- **Responsible Gaming Engine:** Server-enforced asymmetric limits (new/lowered limits apply immediately; increases/removals queue 24h in `pending_limit_changes` and auto-promote on maturity), non-shortenable cooling-off & self-exclusion, and immediate Redis session eviction.

---

## 2. Local Setup & Supabase Initialization

### Step 1: Install Dependencies
```bash
cd /home/antigravity/bn911-backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### Step 2: Apply Schema in Supabase SQL Editor
Open your Supabase project → **SQL Editor** → execute [`sql/001_initial_schema.sql`](sql/001_initial_schema.sql) and then [`sql/002_admin_cms_referral.sql`](sql/002_admin_cms_referral.sql). Both migrations are idempotent and create all enums, tables (including Admin Payment Channels, Site Notices, Hero Banners, and Referral tracking), `BDT`-only `CHECK` constraints, indexes, and `updated_at` triggers.

### Step 3: Seed Catalog, VIP Tiers, Promotions, Crash History & CMS Defaults
```bash
python -m app.core.seed
```
*(Note: On server startup, if the database is reachable and `games` has `0` rows, `app/main.py` automatically runs `seed_all()` once so fresh deployments never boot with an empty lobby.)*

### Step 4: Run Local API Server
```bash
uvicorn app.main:app --reload --port 8000
```
Health check: `GET http://localhost:8000/health`

### Run Offline Test Suite (No External Postgres/Redis Needed)
```bash
pytest -v
```

---

## 3. SoftAggregator Operator Go-Live Checklist

1. Obtain your operator credentials from SoftAggregator and store them strictly in backend environment variables (never in the frontend):
   - `SOFTAGGREGATOR_API_LOGIN`
   - `SOFTAGGREGATOR_API_PASSWORD`
   - `SOFTAGGREGATOR_SALT_KEY`
2. Register your production seamless-wallet callback URL in the SoftAggregator back office:
   - `https://<your-api-domain>/api/v1/callbacks/softaggregator`
3. Confirm **`BDT`** currency is enabled on your SoftAggregator operator account.
4. Configure `SOFTAGGREGATOR_ALLOWED_IPS=85.122.129.59` (SoftAggregator's fixed production IP) and `SOFTAGGREGATOR_TIMESTAMP_TOLERANCE_SECONDS=30`.
5. Set `SOFTAGGREGATOR_REQUIRE_HMAC_HEADER=true` if `X-Signature` HMAC verification is enabled with SoftAggregator.
6. Switch `SOFTAGGREGATOR_MODE=live` and verify `/api/v1/games/sandbox-bet` returns `403`.

---

## 4. Production Deployment Notes (Render / Google Cloud Run)

- **Supabase Pooler:** Use the Supabase Transaction Pooler URL (`port 6543` / `pooler.supabase.com`); `app/core/database.py` detects it automatically and disables `asyncpg` statement caching cleanly.
- **Redis:** Set `REDIS_URL` to a managed Redis instance (Upstash / Redis Cloud / Memorystore). `APP_ENV=production` strictly rejects startup without `REDIS_URL` or with placeholder JWT secrets.
- **Admin Bootstrap:** Set `ADMIN_BOOTSTRAP_EMAIL` to your owner account email so registering or signing in with that email automatically grants `is_admin=true` for `/api/v1/admin/*` management (bKash/Nagad channels, deposit/withdrawal approvals, notice board popups, and homepage banners).
- **CORS:** Set `CORS_ORIGINS` and `FRONTEND_BASE_URL` to your deployed Next.js domain (e.g., `https://bn911.example.com`).
- **Start Command:** `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}`
