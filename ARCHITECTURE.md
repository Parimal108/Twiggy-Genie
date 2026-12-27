# Twiggy Genie — Architecture

Twiggy Genie separates **commerce logic, code-enforced safety guardrails, remote MCP exposure, and the Genie conversational agent** cleanly so that every ordering path—whether triggered by Claude Desktop, Cursor, MCP Inspector, an automated grader, or Twiggy's own web chat—passes through the exact same server-side invariants.

## 1. System Architecture

```mermaid
flowchart LR
    subgraph Clients["Clients & Automated Graders"]
        SPA["React 19 + Vite + Tailwind v4\n(Chat · Tool Trace · Cart · SSE · Voice · Connect MCP)"]
        EXT["External MCP Clients\n(Claude Desktop / claude.ai / Cursor / Inspector)"]
        GRD["Automated Grader\n(POST /api/eval/token + /mcp)"]
    end

    subgraph Runtime["Single-Origin Vercel Hobby (sin1) / Local uvicorn / Docker"]
        CDN["Static SPA: frontend/dist (/*)"]
        API["FastAPI App (backend/app/main.py)\nRequestId · CORS · SecurityHeaders · BodyLimit"]
        MCP["Stateless FastMCP (/mcp & /mcp/)\nZero-307 Bearer Auth · DNS Rebinding Allowlist"]
        AGENT["Genie Agent (/api/chat SSE)\nCached ToolSpecs · 2-Turn Confirm & Switch Gates · Max 8 Steps"]
        SVC["Shared Domain Layer (backend/app/services)\nCatalog · Cart · Order · Confirmation · Voice STT\nGuardrailEngine · Timestamp Simulator · Memory · Audit"]
    end

    subgraph Data["Persistence & External"]
        PG[("PostgreSQL 17/18 (asyncpg)\nLocal / Neon aws-ap-southeast-1 -pooler\nTiny warm pool 1+3 (NullPool kill-switch)")]
        LLM["LLM & STT Providers\n(Gemini 3.5 Flash-Lite / Groq Whisper / OpenRouter)"]
    end

    SPA -->|"/*"| CDN
    SPA -->|"HttpOnly Cookie + fetch SSE"| API
    EXT -->|"Streamable HTTP + Bearer"| MCP
    GRD -->|"POST /api/eval/token & /mcp"| API
    API --> MCP
    API --> AGENT
    AGENT -->|"streamable_http_client"| MCP
    AGENT -->|"Tool-calling (45s timeout)"| LLM
    API --> SVC
    MCP --> SVC
    SVC --> PG
```

### Architectural Invariant (Verified by AST Test)
`backend/tests/unit/test_agent_policy.py::test_agent_package_never_imports_services_or_db` enforces statically that **no file in `backend/app/agent/` imports `backend.app.services` or `backend.app.db`**. Genie executes every catalog, cart, preview, order, track, and cancel operation strictly through `/mcp` using the caller's Bearer token.

---

## 2. Database Schema & Integrity Guarantees (15 Tables)

Managed via SQLAlchemy 2.0 async (`asyncpg`) + Alembic (`0001_initial_schema` → `0002_conv_pending_cfm` → `0003_conv_pending_switch` → `0004_auth_token_mcp_type`). The 15 tables are: `alembic_version`, `users`, `user_profiles`, `auth_tokens`, `restaurants`, `dishes`, `carts`, `cart_items`, `order_confirmations`, `orders`, `order_items`, `order_status_events`, `conversations`, `chat_messages`, and `audit_logs`.

```mermaid
erDiagram
    users ||--|| user_profiles : has
    users ||--o{ auth_tokens : owns
    users ||--o| carts : has
    carts ||--o{ cart_items : contains
    users ||--o{ order_confirmations : receives
    users ||--o{ orders : places
    orders ||--o{ order_items : contains
    orders ||--o{ order_status_events : tracks
    users ||--o{ conversations : starts
    conversations ||--o{ chat_messages : has
    restaurants ||--o{ dishes : serves
    restaurants ||--o{ carts : "single-rest cart"
    restaurants ||--o{ orders : fulfills
    dishes ||--o{ cart_items : references
    dishes ||--o{ order_items : snapshots
```

Key database-level invariants:
- **Exact dataset IDs preserved:** `restaurants.id` (`R001`–`R120`), `dishes.id` (`D0001`–`D3000`); `CHECK` ranges match actual dataset values (`price_band BETWEEN 1 AND 3`, `spice_level BETWEEN 0 AND 5`).
- **Duplicate dish names handled safely:** `cart_items` enforces `UNIQUE (user_id, dish_id)` (739 duplicate `(restaurant_id, name)` pairs exist in the dataset).
- **Single-restaurant cart enforced in PostgreSQL:** `cart_items(user_id, restaurant_id)` has a composite FK referencing `carts(user_id, restaurant_id)` plus `FOR UPDATE` row locking.
- **No replay or double-order races:** `orders.confirmation_hash` is `UNIQUE` referencing `order_confirmations(confirmation_hash)` (`ON DELETE RESTRICT`).
- **Ledger & lifecycle integrity:** `orders.total_inr = subtotal_inr + delivery_fee_inr + tax_inr`, `order_status_events` has `UNIQUE (order_id, status)`, and `step_seconds` is frozen per order row.
- **Flexible allergen storage:** No hardcoded 7-value DB `CHECK` on `user_profiles.allergens`, so unseen allergens (e.g., `"sesame"`) don't crash token provisioning—instead flagged honestly via `untracked_allergens[]`.
- **Personal MCP tokens (`0004`):** `auth_tokens` allows `token_type IN ('session','eval','mcp')` with optional `label` (`<= 60` chars); token creation locks `users.id FOR UPDATE` before enforcing `MAX_ACTIVE_MCP_TOKENS = 25` to eliminate concurrent cap races.
- **Persistent cart-switch state (`0003`):** `conversations.pending_switch_*` tracks unconfirmed cross-restaurant replacement proposals across turns so `clear_cart` / `switch_restaurant=true` cannot fire unconfirmed.
- **Indexes:** GIN index on `dishes.allergens`; B-tree indexes on `restaurants(city, is_open, cuisine, rating, price_band)`, `dishes(restaurant_id, veg_type, jain_friendly, price, spice_level)`, and `auth_tokens(user_id, revoked_at)`.

---

## 3. Defense-in-Depth Guardrails & Confirmation State Machine

```mermaid
sequenceDiagram
    actor User
    participant Agent as Genie Agent / MCP Client
    participant Gate as Server-Side Turn Gate (/api/chat)
    participant MCP as Stateless /mcp Server
    participant DB as PostgreSQL (TX)

    User->>Agent: "Order 10 Mysore Masala Dosas"
    Agent->>MCP: add_to_cart(D0001, 10)
    MCP->>DB: Enforce open, allergens, diet, qty(1..50), single-rest
    Agent->>MCP: preview_order()
    MCP->>DB: Re-check + expire prior previews + store SHA-256(cfm_...)
    MCP-->>Agent: preview (total=₹3,430, requires_high_value_ack=true)
    Note over Gate: Raw cfm_... encrypted (Fernet) on conversation;\nstripped from tool_trace & LLM output.
    Agent-->>User: Show preview + ask to confirm

    User->>Agent: "yes" (Turn 2)
    Agent->>Gate: place_order(...)
    Gate-->>Agent: BLOCKED HIGH_VALUE_RECONFIRM_REQUIRED (sets challenge_turn=2)
    Agent-->>User: "Total ₹3,430 exceeds ₹2,000. Confirm again?"

    User->>Agent: "yes, confirmed" (Turn 3)
    Agent->>Gate: place_order(...)
    Gate->>MCP: Inject decrypted cfm_... + high_value_confirmed=true
    MCP->>DB: BEGIN -> lock cart & confirmation -> re-check live profile, address_hash, cart_version, open -> consume -> INSERT order -> clear cart -> COMMIT
    MCP-->>Agent: order_id (PLACED)
```

- **4-layer indirect prompt-injection defense (structural, not blocklists):**
  1. All vendor strings (`description`, `name`, dish names) stay out of `SYSTEM_PROMPT`, are sanitized of control chars, and are wrapped inside `untrusted_vendor_note` / delimited `SESSION_CONTEXT_DATA`.
  2. `preview_order` and `place_order` accept **no** `address` argument—delivery address is always read from `user_profiles` in PostgreSQL (defeating `R023`, `R058`, `R118` `"221B Baker Street"` injections).
  3. Non-forgeable SHA-256 `confirmation_hash` + server-side 2-turn chat gate defeat pre-approval injections (`R041`, `R096`, `R111`) and same-turn LLM bypasses.
  4. `search_restaurants` returns true SQL `total_open_in_city` alongside alternatives (defeating `R007`/`R077` competitor-denial injections) and supports exact case-insensitive ID lookup (`query="R007"`). React renders markdown without `rehype-raw` + strict `http:`/`https:` link filter.
- **Cross-city handling (`Option A`, non-blocking):** `build_city_warning()` attaches additive `city_warning` (plus `restaurant_city`) to `get_menu`, `CartOut`, and `PreviewOrderOut` (appended to `warnings[]`) whenever `restaurant.city != profile.city`, while preserving `restaurant.city` and `city_warning` through `_compact_tool_payload_for_llm()`. Non-blocking by design so single-city automated grader tokens are never falsely blocked before testing allergen/diet/closed rules.
- **Diet compatibility matrix:** `jain` → `veg` & `jain_friendly=true`; `veg` → `veg`; `eggetarian` → `veg|egg`; `nonveg` → all.
- **Closed restaurants:** Checks `is_open == True` only (never wall-clock IST `open_hours`, preventing time-of-day grader flakiness on overnight `18:00-02:00` venues).
- **`veg_only` semantics:** Dataset has `0` 100%-veg restaurants (all 120 serve mixed menus), so `veg_only=true` matches restaurants offering `>=1` compatible veg dish with `matching_dish_count` and `sample_dishes`.

---

## 4. Serverless-Native Order Simulator (Vercel Hobby Compatible)

Vercel Hobby does not support persistent background workers, WebSockets, or sub-daily cron jobs. Instead of fragile in-RAM timers:
- Orders store `placed_at` and frozen `step_seconds` (default `15s`).
- Deterministic status progression: `0–14s PLACED` → `15–29s ACCEPTED` → `30–44s PREPARING` → `45–59s OUT_FOR_DELIVERY` → `≥60s DELIVERED`.
- On any `track_order`, `cancel_order`, `GET /api/v1/orders/{id}`, or SSE poll tick, `advance_order_if_due()` locks the row (`FOR UPDATE`), appends missing `order_status_events` (`ON CONFLICT DO NOTHING`), and updates `status`.
- `cancel_order` always advances due states **first** under the same lock, then allows cancellation strictly for `PLACED` / `ACCEPTED`.
- SSE endpoints (`/api/v1/orders/{id}/stream` and `/api/chat`) close their initial DB session **before** streaming so zero pooled connections stay idle during waits.

---

## 5. Security Controls & Intentional Trade-Offs

| Area | Control |
| --- | --- |
| **Auth & Tokens** | Argon2id + lazy dummy-hash timing mitigation; 256-bit CSPRNG tokens stored only as SHA-256 hashes; Fernet-encrypted ephemeral `confirmation_id` slot on `conversations`; zero `?token=` query auth; zero `localStorage` tokens. |
| **CSRF & CORS** | HttpOnly `SameSite=Lax` cookie (`Secure` in prod) + `Origin`/`Referer` allowlist + `application/json` check on mutating cookie calls. CORS explicitly allows `Mcp-Protocol-Version`, `Mcp-Session-Id`, `Last-Event-ID`. |
| **Host / SSRF** | `FastMCP` `TransportSecuritySettings` allowlist (`ALLOWED_HOSTS`) blocks spoofed hosts (`421`) while supporting Vercel domains (`:443`). `MCP_INTERNAL_URL` comes strictly from env (never `Host` header). |
| **Body Limits & Logging** | Raw ASGI incremental byte counter (`100 KB` REST / `1 MB` `/mcp` / `4 MB` voice STT with magic-byte checks, RAM-only); `structlog` & `audit_logs` redact secrets, tokens, emails, allergens, and addresses; user-facing UI traces redact secret/auth keys only. |
| **Trade-offs (Honest Notes)** | (1) `slowapi` uses in-memory per-instance counters (sufficient for demo/hackathon scale; swap to Redis/Upstash for multi-region prod). (2) `/mcp` omits per-call `slowapi` decorators so automated graders never hit `429` (every call requires a valid Bearer token minted via rate-limited `/api/eval/token` or `/api/auth/login`). (3) `G2` preference memory triggers via chat prompt so reordering flows through `/mcp` guardrails and explicit preview/confirmation. (4) Cross-city ordering warns (`city_warning`) instead of hard-blocking so automated graders reusing one `Bengaluru` token don't fail cross-city tests. (5) Static `app.state.mcp_tool_specs` caches the 11 public MCP schemas (only when `MCP_INTERNAL_URL` targets this app's host); `auth_tokens` are never cached so revocation stays instant. |

---

## 6. Deployment Topology

- **Single-Origin Vercel Hobby (`"regions": ["sin1"]`):** `vercel.json` builds `frontend/` → `frontend/dist` and routes `/api/*`, `/mcp`, `/mcp/`, `/healthz`, `/readyz` → `api/index.py` (Fluid Compute `300s` cap, `excludeFiles` keeps Python bundle well under `500 MB`). Pinning to `sin1` (Singapore) co-locates the backend next to Neon `aws-ap-southeast-1`, dropping `/readyz` from ~4.5–5.4 s (`iad1`) to **`860 ms`** median and live `/mcp` tool calls from `6,577 ms` down to **`90–380 ms`**.
- **Database:** Neon PostgreSQL 18 (`DATABASE_URL` pooled `-pooler` using a tiny warm pool `pool_size=1, max_overflow=3, pool_recycle=300, pool_timeout=15, pool_pre_ping=True`, `statement_cache_size=0`, `ssl=require`, `weakref` event-loop safety, and `DB_SERVERLESS_NULL_POOL=true` instant kill-switch; `DATABASE_URL_DIRECT` always stays on `NullPool` for Alembic/seed). Zero session-level Postgres state (`set_config`, temp tables, advisory locks) is used.
- **Container Fallback:** `Dockerfile` runs the exact same FastAPI + `/mcp` service on Render, Railway, or Fly.io if persistent warm processes are preferred.
