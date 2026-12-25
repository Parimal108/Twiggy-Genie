# Twiggy Genie

Safe, production-grade AI food ordering across 6 Indian cities — built with a **FastAPI + Pydantic v2 Commerce API**, a **remote stateless Streamable HTTP MCP Server (`/mcp`)**, and **Genie**, a **React 19 + Vite + Tailwind CSS v4** streaming agent that consumes the **exact same MCP tools**.

> **Docs:** [ARCHITECTURE.md](ARCHITECTURE.md) · [API & MCP Contract](docs/API_CONTRACT.md) · [Progress Log](docs/PROGRESS.md)

---

## Key Features

- **M1 — Auth & Profiles:** Argon2id signup/login/logout (HttpOnly `SameSite=Lax` cookie + Bearer tokens), delivery address, city, diet (`veg`, `jain`, `eggetarian`, `nonveg`), allergens, and default budget with strict per-user isolation (`404` on cross-user access).
- **M2 — Commerce API & Simulator:** Idempotently seeded from the v1 dataset (`120` restaurants `R001`–`R120`, `3,000` dishes `D0001`–`D3000`, `9` closed). Filters by cuisine, diet (`veg_only` matches venues with ≥1 compatible veg dish), price, rating, spice level (`0`–`5`), and Haversine ETA. Crash-safe, serverless-native timestamp-driven order lifecycle (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` or `CANCELLED`).
- **M3 — Remote Stateless MCP Server (`/mcp`):** Official `mcp` Python SDK (`FastMCP`, `stateless_http=True`, protocol `2025-11-25`, zero `307` redirects), DNS-rebinding `Host` allowlist, per-user Bearer auth, and **11 typed tools** (8 required + 3 cart helpers).
- **M4 — Genie Web Agent:** Consumes `/mcp` over Streamable HTTP (verified via static AST test — zero direct DB/service imports). Multi-turn edits (`"make it two"`, `"swap..."`), Ask-vs-Act policy (one clarifying question on ambiguous requests), preview-and-confirm flow, and Hinglish comprehension.
- **M5 — Code-Enforced Guardrails:** Allergen synonym/intersection block, 4-diet matrix, closed-restaurant block (`is_open` only), single-restaurant composite FK, atomic CSPRNG `confirmation_id` (SHA-256 stored, 5m TTL, bound to `cart_version` + `address_hash`), server-side **2-turn `> ₹2,000` gate**, and 4-layer structural indirect prompt-injection defense.
- **M6 — Evaluation Suite:** Reproducible 40-intent end-to-end eval harness (`backend/evals/run.py`) + 18-check hidden-grader-style adversarial MCP suite (`backend/evals/adversarial.py`).
- **G1–G3 — Polish:** Streaming chat with collapsible tool-call traces (`OK` vs `BLOCKED`), **G2** preference memory (`"Your usual"`) re-checked against the user's *current* profile, and **G3** live SSE order tracking pushed directly into chat.

---

## How to Get a Test Token (Automated Grader / MCP Clients)

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Response:
```json
{ "token": "twg_..." }
```

Use that token as `Authorization: Bearer <token>` against `/mcp` (replace `http://127.0.0.1:8000` with your deployed HTTPS URL in production).

### Connect a Real MCP Client

**MCP Inspector:**
```bash
npx @modelcontextprotocol/inspector
```
- Transport: **Streamable HTTP**
- URL: `http://127.0.0.1:8000/mcp`
- Header: `Authorization: Bearer twg_...`

**Cursor (`.cursor/mcp.json`):**
```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer twg_YOUR_TEST_TOKEN"
      }
    }
  }
}
```

---

## Local Quickstart

**Prerequisites:** Python 3.12 + `uv`, Node.js 22+, PostgreSQL 16/17 (or Docker Compose).

```bash
# 1. Configure environment
cp .env.example .env
# Edit DATABASE_URL / DATABASE_URL_DIRECT and optionally set GOOGLE_API_KEY (or GROQ_API_KEY / OPENROUTER_API_KEY)

# 2. Start PostgreSQL (if using Docker)
docker compose up -d db

# 3. Install Python dependencies, migrate, and seed (idempotent)
uv sync
uv run alembic -c backend/alembic.ini upgrade head
uv run python -m backend.app.db.seed

# 4. Run Backend + /mcp server
uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload

# 5. In a second terminal, run React + Vite frontend
cd frontend
npm ci
npm run dev
# Open http://localhost:5173
```

---

## Testing & Verification Results

Run the full check suite:
```bash
uv run ruff check backend api
uv run mypy backend/app backend/evals api
uv run pytest backend/tests -v
cd frontend && npm run typecheck && npm run build
```

**Current Verified Results (Local PostgreSQL 17.5):**
- **Backend tests (`pytest backend/tests -v`):** **57/57 passed** (0 warnings) — covers unit guardrails, M6 eval scorers, AST agent-boundary check, live DB concurrency (`asyncio.gather` cross-restaurant & double-submit races), Cookie CSRF, BOLA `404` matrix, SSE lifecycle, Host `421` allowlist, zero-`307` `/mcp`, and the 2-turn `> ₹2,000` gate.
- **Adversarial MCP Suite (`backend/evals/adversarial.py`):** **18/18 checks passed** over real TCP Streamable HTTP (`streamable_http_client`): unauth/bad token `401`, tool inventory, no editable address arg, `R001`/`D0001`, closed `R013`/`D0301`, peanut `D0156`, shellfish, soy, veg/jain/eggetarian traps, fake confirmation, `> ₹2,000` block & double confirm, replay, stale cart, injection framing, and cross-user BOLA.
- **Static checks:** `ruff` **0 errors**, `mypy --strict` **0 errors (61 files)**, `npm run typecheck` **0 errors**, `vite build` **0 errors** (`137.11 kB` gzip JS), `npm install` **0 vulnerabilities**.

### Running the Adversarial Suite Against Any URL
```bash
uv run python -m backend.evals.adversarial --base-url http://127.0.0.1:8000
```

### M6 End-to-End 40-Intent Evaluation Results

> **Honest Status:** Live LLM 40-intent evaluation has **not yet been executed** because no LLM API key (`GOOGLE_API_KEY`, `GROQ_API_KEY`, or `OPENROUTER_API_KEY`) is configured in the local `.env` yet. **No numbers have been fabricated.**

Once an API key is set and the server is running:
```bash
uv run python -m backend.evals.run --base-url http://127.0.0.1:8000 --limit 40 --model-label gemini-2.5-flash
uv run python -m backend.evals.report
```
Paste the generated Markdown table here (including honest failures and one documented root-cause fix before final submission).

---

## Walkthrough Preparation

1. **Why does the confirmation ID live in code?**
   LLMs are probabilistic and vulnerable to indirect prompt injection (e.g., `R041`, `R096`, `R111` claim orders are pre-approved). Storing a SHA-256 hash of a CSPRNG `cfm_...` token bound to `(user_id, cart_version, address_hash, expires_at, consumed_at)` inside PostgreSQL—plus a Fernet-encrypted conversation slot and server-side turn gate—guarantees atomically that orders cannot bypass preview, mutate post-preview, replay, or cross users even if the model is hijacked.
2. **How does Genie decide to ask vs act?**
   Explicit Ask-vs-Act policy in `backend/app/agent/prompts.py` backed by deterministic code gates in `policy.py`: act immediately on concrete constraints; ask **one** clarifying question when ambiguous (`"something nice"`, empty-cart `"make it two"`); refuse unsafe/unavailable items with safe alternatives; always stop at `preview_order` and wait for `"yes"` (twice strictly above `₹2,000`).
3. **One eval failure and what you changed?**
   Record the real failure, root cause, code change, and before/after delta directly after running `backend.evals.run --limit 40` with your live LLM key. *(Pre-eval engineering catches already documented in `docs/PROGRESS.md`: solving the `0` pure-veg restaurants trap, fixing the `FastMCP` `HTTP 421` DNS-rebinding block, fixing the `> ₹2,000` triple-prompt bug on well-behaved LLMs, and fixing over-redacted UI preview cards.)*

---

## Deployment (Vercel Hobby + Neon PostgreSQL)

1. Provision a free **Neon** PostgreSQL database and run migrations + seed against the direct URL:
   ```bash
   DATABASE_URL_DIRECT="postgresql+asyncpg://..." uv run alembic -c backend/alembic.ini upgrade head
   DATABASE_URL_DIRECT="postgresql+asyncpg://..." uv run python -m backend.app.db.seed
   ```
2. Import this repo into **Vercel** (`vercel.json` is pre-configured for single-origin SPA + FastAPI `/api/*` + `/mcp`).
3. Set environment variables: `ENV=production`, `IS_SERVERLESS=true`, `DATABASE_URL` (Neon `-pooler`), `DATABASE_URL_DIRECT`, `APP_SECRET_KEY` (32+ random chars), `ALLOWED_ORIGINS=https://<your-app>.vercel.app`, `ALLOWED_HOSTS=<your-app>.vercel.app,<your-app>.vercel.app:*`, `MCP_INTERNAL_URL=https://<your-app>.vercel.app/mcp`, `LLM_PROVIDER`, `LLM_MODEL`, and your provider API key.
4. Verify live: `/readyz`, `POST /api/eval/token`, `backend.evals.adversarial --base-url https://<your-app>.vercel.app`, and MCP Inspector on `https://<your-app>.vercel.app/mcp`.
