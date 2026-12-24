# Progress Log — Twiggy Genie

## Current Status
- **Phase 0: Foundation, Tooling & Database Setup** — **COMPLETE** (verified live against PostgreSQL 17.5).
- **Phase 1: Domain Services & Code-Enforced Guardrails** — **COMPLETE** (30/30 unit + live DB tests passing, `ruff` + `mypy --strict` clean across 31 source files). Ready for **Phase 2: Commerce REST API, Auth/CSRF & Security Middleware**.

## Completed in Phase 0
- Created repo root scaffold: `.gitignore` (ignores `.env`, `1797832421911-twiggy_genie_v1/`), `.env.example`, local `.env`, `docker-compose.yml` (PostgreSQL 16), `pyproject.toml`, `uv.lock` (96 packages installed via `uv sync`; total `.venv` site-packages incl. dev tools = **141.6 MB**, well under Vercel Hobby 500 MB limit).
- Copied `restaurants.json`, `dishes.json`, `intents.json` into `backend/data/` (original folder untouched).
- Implemented `backend/app/core/{config,logging,security,errors,geo}.py`:
  - Fail-fast `pydantic-settings` invariants for production secrets, CORS, and HTTPS `MCP_INTERNAL_URL`.
  - `structlog` JSON logging with strict secret/PII redaction processor.
  - Argon2id password hashing + dummy-hash timing mitigation, CSPRNG tokens (`twg_`, `cfm_`, `ORD-`), SHA-256 hashing, `address_hash`, `escape_like`, `redact_dict`.
  - Verified 6-city centroids, city alias normalization, Haversine ETA (`25 km/h`).
- Implemented `backend/app/db/{session,models,seed}.py` (SQLAlchemy 2.0 async + `asyncpg` with Neon PgBouncer `statement_cache_size=0` / `NullPool` serverless toggle + libpq query param sanitizer) covering all **14 tables** with composite `cart_items` FK, `UNIQUE (order_id, status)`, GIN index on `dishes.allergens`, and strict `CHECK` constraints (fixed SQLAlchemy 2.1 `postgresql.REAL`).
- Created Alembic setup (`backend/alembic.ini`, `env.py`, `script.py.mako`, `versions/0001_initial_schema.py`), thin Vercel entrypoint `api/index.py`, and unit tests (`backend/tests/unit/test_phase0_core.py`).
- Verified installed `mcp==1.30.0` `FastMCP.__init__` signature (`stateless_http`, `streamable_http_path`, `json_response`, `transport_security`).

## Verification Results (Phase 0)
- `uv run --offline ruff check backend api` → **All checks passed**
- `uv run --offline mypy backend/app api` (`strict = true`) → **Success: no issues found in 12 source files**
- `uv run --offline pytest backend/tests/unit -v` → **6 passed in 2.60s** (0 warnings)
- `uv run --offline alembic -c backend/alembic.ini upgrade head --sql` → **Clean PostgreSQL DDL generated**
- Live DB verification (`twiggy` on PostgreSQL 17.5) → **PASSED**:
  - `alembic -c backend/alembic.ini upgrade head` applied `0001_initial_schema` cleanly (14 app tables + `alembic_version` = 15).
  - `python -m backend.app.db.seed` run **twice**: `restaurants=120`, `dishes=3000`, `closed_restaurants=9` both times (idempotent).
  - Verified exact IDs: `R001` (`Chaat Hub 1`, Bengaluru, open), `D0001` (`Mysore Masala Dosa`, `veg`, ₹343), closed (`R013`, `R026`, `R039`, `R052`, `R065`, `R078`, `R091`, `R104`, `R117`).

## Completed in Phase 1
- Pydantic v2 schemas & normalizers in `backend/app/schemas/{common,auth,profile,eval,catalog,cart,order}.py` (diet/city/allergen alias normalization, untracked allergen honesty, `extra="forbid"`, canonical `price` field).
- Domain & guardrail services in `backend/app/services/{audit,guardrails,auth,profile,catalog,cart,confirmations,simulator,orders,memory}.py`:
  - `GuardrailEngine`: closed-restaurant (`is_open` only), allergen intersection, 4-diet matrix, `> ₹2,000` high-value threshold, untrusted vendor text sanitizer.
  - `auth.py` / `profile.py`: Argon2id + dummy-hash timing mitigation, CSPRNG SHA-256 tokens, eval user provisioning (`password_hash="!"`), centroid fallback.
  - `catalog.py`: `veg_only` = `>=1` compatible dish (solves 0 pure-veg venues), escaped `ILIKE` wildcards, Haversine ETA, `get_menu` works for closed venues (`is_open=False` warning).
  - `cart.py`: guardrails run **before** `switch_restaurant` clears cart, `FOR UPDATE` row lock + composite FK, additive qty cap `1..50`, `carts.version` bump.
  - `confirmations.py`: supersedes prior unconsumed preview, SHA-256 CSPRNG `cfm_...` bound to `cart_version` + `address_hash` + 5m TTL.
  - `simulator.py`: timestamp-driven `advance_order_if_due` (`ON CONFLICT DO NOTHING` on `UNIQUE (order_id, status)`).
  - `orders.py`: atomic `place_order` TX (consistent lock order: `carts` → `order_confirmations`), live profile/address/price re-check, `> ₹2,000` double confirm + `high_value_challenged_at`, `cancel_order` advance-then-cancel under row lock.
  - `memory.py`: G2 `"your usual"` re-checked through `GuardrailEngine` against current profile.
- Tests: `backend/tests/unit/test_guardrails_and_schemas.py` + `backend/tests/integration/test_phase1_services.py` (cleans up all synthetic users cleanly).

## Verification Results (Phase 1)
- `uv run --offline ruff check backend api` → **All checks passed**
- `uv run --offline mypy backend/app api` (`strict = true`) → **Success: no issues found in 31 source files**
- `uv run --offline pytest backend/tests -v` → **30 passed in 5.10s** (0 warnings; covers concurrent `add_to_cart`, concurrent double-submit `place_order`, replay/expiry/stale-cart/address/allergen-after-preview, `> ₹2,000`, simulator lifecycle, cancel race, G2 memory re-check, and audit redaction)
- Live DB cleanliness check → `users=0, orders=0, restaurants=120, dishes=3000`

## Next Step
- Begin **Phase 2: Commerce REST API, Auth/CSRF & Security Middleware** (`routers/`, `core/middleware.py`, `app/main.py`, SSE order tracking stream, and full HTTP integration tests).
