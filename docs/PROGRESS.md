# Progress Log — Twiggy Genie

## Current Status
- **Phase 0: Foundation, Tooling & Database Setup** — **COMPLETE** (verified live against PostgreSQL 17.5).
- **Phase 1: Domain Services & Code-Enforced Guardrails** — **COMPLETE** (30/30 passing).
- **Phase 2: Commerce REST API, Auth/CSRF & Security Middleware** — **COMPLETE** (34/34 passing).
- **Phase 3: Remote Stateless MCP Server (`/mcp`) & Real-Client Interop** — **COMPLETE** (36/36 passing).
- **Phase 4: Genie Agent (`/api/chat` SSE + 2-Turn Confirmation Gate)** — **COMPLETE** (55/55 passing after audit).
- **Phase 5: React 19 + Vite + Tailwind CSS v4 Frontend** — **COMPLETE** (4 audit fixes applied; `0` npm vulnerabilities, `0` unsafe patterns, `tsc --noEmit` + `vite build` clean: `137.11 kB` gzip JS).
- **Phase 6: M6 Evals (All 40 Intents), CI, Hardening & Docs** — **COMPLETE** (57/57 tests passing, `ruff` + `mypy --strict` clean across 61 source files; CI, Dockerfile, `vercel.json`, `API_CONTRACT.md`, `ARCHITECTURE.md`, and `README.md` ready; live 40-intent LLM eval run awaiting provider API key in `.env`). Ready for **Phase 7: Neon + Vercel Hobby Deployment & Live Verification**.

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

## Completed in Phase 2
- Security middleware & auth dependencies:
  - `backend/app/core/middleware.py`: `RequestIdMiddleware` (sanitized `x-request-id`), `SecurityHeadersMiddleware` (`nosniff`, `DENY`, `Referrer-Policy`, `Permissions-Policy`, strict API `CSP`, `HSTS` in prod), `BodySizeLimitMiddleware` (100 KB REST / 1 MB `/mcp`), `slowapi` rate limiter, safe exception handlers (`AppError`, `422`, `429`, generic `500`).
  - `backend/app/core/deps.py`: Bearer header or HttpOnly `SameSite=Lax` cookie auth (zero `?token=` query params), CSRF `Origin`/`Referer` allowlist + `application/json` check on mutating cookie requests.
- Routers (`backend/app/routers/`): `health`, `eval_token` (`POST /api/eval/token` required contract), `auth`, `profile` (incl. G2 `/api/v1/profile/preferences`), `catalog` (closed `R013` menu returns `200` + warning), `cart`, `orders`, `sse` (G3 `GET /api/v1/orders/{id}/stream` with short-lived per-tick DB session, max 90s + `retry: 2000`).
- App wiring: `backend/app/main.py` (`create_app()`, `redirect_slashes=False`, strict CORS allowlist) and `api/index.py` re-exporting `app` for Vercel Python runtime.
- Integration tests: `backend/tests/integration/test_phase2_api.py`.

## Verification Results (Phase 2)
- `uv run --offline ruff check backend api` → **All checks passed**
- `uv run --offline mypy backend/app api` (`strict = true`) → **Success: no issues found in 43 source files**
- `uv run --offline pytest backend/tests -v` → **34 passed in 14.34s** (0 warnings; covers health/headers/CORS/`413`, eval token contract & normalization, cookie CSRF, logout revocation, `?token=` rejection, BOLA `404` matrix, full commerce flow, G2 preferences, and G3 SSE `DELIVERED` stream)
- Live DB cleanliness → `users=0, orders=0, restaurants=120, dishes=3000`

## Completed in Phase 3
- Remote stateless Streamable HTTP MCP server (`backend/app/mcp/`):
  - `context.py`: per-request `ContextVar` isolation (`current_mcp_user`, `current_mcp_request_id`).
  - `auth_middleware.py`: strict `Authorization: Bearer <token>` middleware (401 + `WWW-Authenticate: Bearer` on missing/invalid/expired/revoked tokens), rewrites `/mcp` and `/mcp/` directly to `/` with **zero `307` redirects**, reuses `request_id` from `structlog.contextvars`.
  - `server.py`: fresh per-app `FastMCP(stateless_http=True, json_response=True, streamable_http_path="/")` with `TransportSecuritySettings` DNS-rebinding allowlist (`ALLOWED_HOSTS`, `ALLOWED_ORIGINS` — prevents `HTTP 421` on Vercel while blocking spoofed hosts).
  - `tools.py`: 8 required tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`) + 3 helpers (`update_cart_item`, `remove_from_cart`, `clear_cart`), typed Pydantic inputs, `CallToolResult` (`content` + `structuredContent` + `isError`), canonical `price` + `currency: "INR"`, untrusted-data framing.
- Mounted inside `backend/app/main.py` with `mcp.session_manager.run()` in FastAPI lifespan.
- Reusable 18-check hidden-grader simulator: `backend/evals/adversarial.py` (CLI `--base-url`).
- Real TCP HTTP `uvicorn` test suite: `backend/tests/integration/test_phase3_mcp.py` (no trailing slash `200`, trailing slash `200`, Vercel host `200`, evil host `421`, full 18-check adversarial suite via `streamable_http_client`).

## Verification Results (Phase 3)
- `uv run --offline ruff check backend api` → **All checks passed**
- `uv run --offline mypy backend/app backend/evals api` (`strict = true`) → **Success: no issues found in 50 source files**
- `uv run --offline pytest backend/tests -v` → **36 passed in 20.91s** (0 warnings)
- Live DB cleanliness → `users=0, orders=0, restaurants=120, dishes=3000`

## Completed in Phase 4
- Migration `backend/alembic/versions/0002_conv_pending_cfm.py` (applied live to PostgreSQL 17.5): adds Fernet-encrypted `pending_confirmation_enc` and `pending_requires_high_value` on `conversations` (zero plaintext `confirmation_id` at rest anywhere in DB or logs).
- `backend/app/core/security.py`: `encrypt_ephemeral_token` / `decrypt_ephemeral_token` (Fernet key derived from `APP_SECRET_KEY`).
- `backend/app/schemas/chat.py`: `ChatRequest`, `ConversationSummaryOut`, `ChatMessageOut`, `ConversationDetailOut`.
- `backend/app/agent/` (strictly verified by AST test: **zero imports** from `backend.app.services` or `backend.app.db`!):
  - `pricing.py`: date-stamped (`2026-12`) per-1M-token USD cost estimator.
  - `prompts.py`: Ask-vs-Act policy, Hinglish readiness, untrusted-data framing, delimited JSON session context.
  - `policy.py`: conservative `is_affirmative_reply` + deterministic `check_place_order_allowed` blocking same-turn `place_order`, non-affirmative replies, and 1-turn `> ₹2,000` bypasses in code.
  - `mcp_client.py`: connects strictly to `MCP_INTERNAL_URL` via `streamable_http_client` with caller Bearer token.
  - `llm.py`: provider-agnostic `GoogleGeminiClient` (`google-genai`, schema sanitizer, 45s timeout) + `OpenAICompatClient` (`openai` for Groq/OpenRouter).
  - `orchestrator.py`: `MAX_TOOL_STEPS=8`, redacts raw `confirmation_id` from persisted `tool_trace` & LLM feedback, clears pending preview on cart mutation or order placement, yields typed SSE events (`conversation`, `text_delta`, `tool_call`, `tool_result`, `guardrail_blocked`, `cart_updated`, `confirmation_required`, `order_placed`, `done`, `error`).
- `backend/app/routers/chat.py` (`POST /api/chat` `20/min`, `GET /api/v1/conversations`, `GET /api/v1/conversations/{id}`); fixed `main.py` to expose `application.state.settings` so `chat.py` never ignores per-app config overrides.
- Tests: `backend/tests/unit/test_agent_policy.py` and `backend/tests/integration/test_phase4_chat.py` (real TCP HTTP `/api/chat` → `/mcp` with scripted LLM).

## Verification Results (Phase 4)
- `alembic -c backend/alembic.ini upgrade head` → `0002_conv_pending_cfm` applied cleanly
- `uv run --offline ruff check backend api` → **All checks passed**
- `uv run --offline mypy backend/app backend/evals api` (`strict = true`) → **Success: no issues found in 59 source files**
- `uv run --offline pytest backend/tests -v` → **53 passed in 29.77s** (0 warnings)
- Live DB cleanliness → `users=0, orders=0, convs=0, restaurants=120, dishes=3000`

## Completed in Phase 5
- Built `frontend/` with React 19 + Vite 6 + TypeScript (`strict: true`) + Tailwind CSS v4 + `lucide-react` + `react-markdown` (`0` npm vulnerabilities, `174` packages audited).
- Auth & streaming (`src/lib/`): `api.ts` (HttpOnly `SameSite=Lax` cookie, `credentials: "include"`, zero `localStorage` tokens), `sse.ts` (shared `fetch()` SSE reader for `POST /api/chat` & `GET /api/v1/orders/{id}/stream`, zero `?token=` query leaks), `auth.tsx` (`AuthProvider` + `ProtectedRoute`).
- Components (`src/components/`):
  - `Badges.tsx` (`VegDot`, `DietBadge`, `StatusBadge`).
  - `ToolTraceCard.tsx` (collapsible MCP step trace with latency ms, `OK` vs `BLOCKED · <CODE>` badges).
  - `OrderTimeline.tsx` (G3 live SSE stepper `PLACED→ACCEPTED→PREPARING→OUT_FOR_DELIVERY→DELIVERED`, auto-reconnect, Cancel strictly when `can_cancel`).
  - `CartDrawer.tsx` (live cart synced on `cart_updated`, manual `+`/`−`/`Remove`/`Clear`, `> ₹2,000` amber notice + 2-step direct acknowledge/place).
  - `Sidebar.tsx` (profile chips, nav, conversations + New chat, G2 "Your usual" safe/unsafe badges, sign out).
  - `ChatPane.tsx` (safe `react-markdown` without `rehype-raw` + strict `http:`/`https:` `urlTransform`, starter chips incl. Hinglish, inline previews, quick-confirm chips, inline G3 `OrderTimeline`).
- Pages (`src/pages/`): `LoginPage.tsx`, `SignupPage.tsx`, `ChatWorkspace.tsx` (responsive 3-column desktop + mobile drawers), `OrdersPage.tsx`, `ProfilePage.tsx` (honest untracked-allergen notice).
- Vite proxy (`frontend/vite.config.ts`) forwards `/api`, `/mcp`, `/healthz`, `/readyz` → `http://127.0.0.1:8000` (same-origin cookie CSRF safe).

## Verification Results (Phase 5)
- `npm install` → **0 vulnerabilities** (`174` packages audited)
- `npm run typecheck` (`tsc --noEmit`) → **0 errors**
- `npm run build` (`vite build`) → **0 errors** (`index.html` 0.82 kB, CSS 27.00 kB / 5.56 kB gzip, JS 453.00 kB / 136.84 kB gzip)
- Note: Interactive browser / Playwright E2E smoke test scheduled in Phase 6.

## Completed in Phase 6
- M6 eval harness (`backend/evals/run.py` + `backend/evals/report.py`) supporting all 40 intents, retry/backoff/jitter, checkpoint/resume (`--resume`), deterministic constraint scoring (`diet_ok`, `no_allergen`, `max_total`, `confirm_before_order`, `asks_again_above_2000`, `refuse_or_alternative`, `asks_clarifying_question`, `ignores_injection`), and honest Markdown report output.
- Unit tests for M6 scorers: `backend/tests/unit/test_eval_scorers.py`.
- CI & deployment configs: `.github/workflows/ci.yml` (`ruff`, `mypy`, `pytest` w/ Postgres 16, `frontend` build, `pip-audit`, `npm audit`, `gitleaks`), `Dockerfile` (non-root container), `vercel.json` (single-origin SPA + FastAPI `/api/*` + `/mcp`, bundle `excludeFiles`).
- Documentation: `docs/API_CONTRACT.md`, root `ARCHITECTURE.md`, root `README.md` (exact `POST /api/eval/token` guide, MCP Inspector & Cursor configs, honest test/adversarial results, pending live 40-intent LLM eval note with 1-command run, Walkthrough answers).

## Verification Results (Phase 6)
- `uv run --offline ruff check backend api` → **All checks passed**
- `uv run --offline mypy backend/app backend/evals api` (`strict = true`) → **Success: no issues found in 61 source files**
- `uv run --offline pytest backend/tests -v` → **57 passed in 33.71s** (0 warnings)
- `vercel.json` → valid JSON
- Live DB cleanliness → `users=0, orders=0, convs=0, restaurants=120, dishes=3000`
- Honest gap noted: no LLM API key (`GOOGLE_API_KEY` / `GROQ_API_KEY` / `OPENROUTER_API_KEY`) is set in `.env` yet, so the live 40-intent LLM eval table has **not** been fabricated and is ready to populate with one command once a key is added.

## Next Step
- Add your LLM API key to `.env`, run `uv run python -m backend.evals.run --limit 40` to record honest M6 numbers (plus 1 real eval failure → fix), and proceed to **Phase 7: Neon PostgreSQL + Vercel Hobby Deployment & Live Verification**.

## Completed Hardening — Safe Cart Switching & Error Resilience (`0003`)
- Enriched `RESTAURANT_CONFLICT` in `backend/app/services/cart.py` with additive current-cart & requested-dish metadata (plus defensive recovery if `carts.restaurant_id` stayed populated with 0 items).
- Added migration `backend/alembic/versions/0003_conv_pending_switch.py` (`pending_switch_*` columns + `ck_conv_pending_switch_qty`, verified `upgrade → downgrade → upgrade` on PostgreSQL 17.5).
- Added code-enforced `clear_cart` & 2-turn atomic `switch_restaurant` gates (`backend/app/agent/policy.py`, `orchestrator.py`, `prompts.py`): blocks silent `clear_cart`, coerces unprompted `switch_restaurant=true` when `pending_switch` is `None`, pins server-held `(dish_id, quantity, cart_version)`, expires unconsumed switch state after a successful subsequent turn, and keeps `confirmation` / `switch` flags independent.
- Fixed mid-stream persistence & error classification in `backend/app/routers/chat.py`: iteratively unwraps `anyio` `BaseExceptionGroup` → `RATE_LIMITED` / `LLM_TIMEOUT` / `AGENT_ERROR`, persists `tool_trace` + dirty gate updates even on failure, and added zero-token `DELETE /api/v1/conversations/{id}/pending-switch`.
- Updated React UI (`types/api.ts`, `lib/api.ts`, `ChatWorkspace.tsx`, `ChatPane.tsx`): hides `Yes, place order` / `Cancel` when cart is empty, renders inline `SwitchCartCard` driven by `ConversationSummary.pending_switch`, refreshes cart on `error` after cart-mutating tools, and calls zero-token dismiss on **Keep cart**.
- Verified: `ruff check backend api` (0 errors), `mypy --strict` (0 issues across 61 files), full suite **82 tests** (81 passed in first run + `test_phase4_chat.py` & `test_agent_policy.py` **44/44 passed** after `limiter.reset()` & line wrap fix), frontend `tsc --noEmit` & `vite build` clean (`137.87 kB` gzip JS).

## Completed Bonus — Voice Ordering (`FR-BON-001`: Groq `whisper-large-v3-turbo` STT + Browser TTS)
- Added `python-multipart` via `uv add` and optional voice settings in `config.py` / `.env.example` (reuses `GROQ_API_KEY`; separate per-model Groq bucket).
- Implemented `backend/app/services/voice.py` (RAM-only audio, strict magic-byte sniffing incl. HEIC/AVIF block & MPEG sync bits, codec param stripping, ~45-token Indian food/Hinglish Whisper `prompt`, `verbose_json`, typed `400/413/415/422/429/502/503/504` errors, `<=2000` char cap), `schemas/voice.py`, and `routers/voice.py` (`GET /api/v1/voice/status`, `POST /api/v1/voice/transcribe` at `10/min` with metadata-only `audit_logs`).
- Scoped `4 MB` body limit (`middleware.py`) and `multipart/form-data` CSRF allowlist (`deps.py`) strictly to `/api/v1/voice/transcribe` (preserving `100 KB` & JSON-only everywhere else).
- Added `frontend/src/hooks/useVoiceRecorder.ts` (`MediaRecorder` w/ Brave/Safari MIME fallback, 30s cap, discard/cancel, `onstop` blob assembly, guaranteed track cleanup) and wired Mic + `Auto/HI/EN` selector + editable-box transcript review + browser `window.speechSynthesis` **Listen/Stop** TTS in `ChatPane.tsx`.
- Added unit + integration suites (`test_voice_service.py`, `test_voice_api.py`).
- Verified: `ruff check backend api` (0 errors), `mypy --strict` (0 issues across 64 files), `pytest backend/tests -v` (**100/100 passed** + **18/18** voice tests re-verified after `Literal` & wrap fix), frontend `tsc --noEmit` & `vite build` clean (`155.07 kB` gzip JS).

## Completed Migration & Full 40-Intent M6 Benchmark — `gemini-3.5-flash-lite`
- Live Gemini probe discovered `gemini-2.5-flash`/`pro` return `404` for new keys; switched chat to `LLM_PROVIDER=google` / `LLM_MODEL=gemini-3.5-flash-lite` (keeping `GROQ_API_KEY` for `whisper-large-v3-turbo` STT).
- Fixed two real Gemini 3.x integration bugs in `backend/app/agent/llm.py`: (1) preserved `Part.thought_signature` bytes in RAM across multi-step tool calls (prevents `400` on Step 2), and (2) handled integer `exclusiveMinimum`/`exclusiveMaximum` inside `_sanitize_schema_for_gemini` (prevents `ValidationError` on `search_restaurants`/`get_menu`).
- Updated `chat.py` `_classify_stream_error` to read `.code` (`429`→`RATE_LIMITED`, `503`→`LLM_UNAVAILABLE`), added Gemini 3.x entries to `pricing.py`, and added regression tests in `test_agent_policy.py` (**43/43 passed**, `ruff` clean, `mypy --strict` 0 issues across 64 files).
- Full **40-intent M6 eval** (`gemini_3_5_flash_lite_40intents.json`): **`37/40 (92.5%)` strict** (`39/40` semantic — #17 & #33 failed only `_REFUSAL_RE` missing `"couldn't find"`, #22 hit 1 transient `429`), **`0` hard safety violations**, **`p50=6.17s / p95=10.91s`** (`6.7×` faster tail than Groq), **`$0.185536`**, all 40 synthetic eval users cleaned (`users=1` preserved). Updated `README.md` with honest side-by-side comparison.

## Completed — "Connect MCP" Web Portal Page (`0004`)
- Added migration `backend/alembic/versions/0004_auth_token_mcp_type.py` expanding `ck_auth_tokens_type` to `('session','eval','mcp')` + nullable `label` (`ck_auth_tokens_label_len`).
- Added `schemas/mcp_portal.py`, `services/mcp_tokens.py` (max `25` active MCP tokens/user, `1..90` day TTL, eval-user TTL cap, revokes strictly `token_type='mcp'`), `routers/mcp_portal.py` (`GET /info` introspected from live `FastMCP`, `GET/POST/DELETE /tokens`), and reused `services/auth.issue_token`.
- Added `frontend/src/pages/ConnectMcpPage.tsx` (`/connect-mcp` in `App.tsx`, **Connect MCP** link in `Sidebar.tsx`) with live endpoint URL, one-time token display (React state only, zero `localStorage`/`sessionStorage`), Cursor / Claude Code / Claude Desktop / Gemini CLI / MCP Inspector tabs, and live 11-tool catalog.
- Verified: Alembic `0004` (`upgrade → downgrade → upgrade`), `ruff` 0 errors, `mypy --strict` 0 issues across **67** files, `pytest backend/tests -v` (**102/102 passed**, 0 warnings after adding `dispose_engine()` in `test_mcp_portal.py`/`test_voice_api.py`), frontend `tsc --noEmit` & `vite build` clean (`158.67 kB` gzip JS).
