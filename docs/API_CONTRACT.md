# Twiggy Genie — API & MCP Contract Reference

## 1. Required Automated-Grader Contract

### `POST /api/eval/token`
Unauthenticated (rate-limited `60/min/IP`). Provisions a fresh isolated user (`is_eval_user=true`, password login disabled) and returns a Bearer token valid for 2 hours on `/mcp` and REST endpoints.

**Request (`application/json`, `extra="forbid"`):**
```json
{
  "diet": "veg" | "jain" | "eggetarian" | "nonveg",
  "allergens": ["peanut"],
  "city": "Bengaluru",
  "budget": 500
}
```
- `budget` is optional (defaults to `500`, range `1..100000`).
- `allergens` is optional (defaults to `[]`, max `20`, normalized for case/plurals/hyphens/synonyms; untracked allergens outside the 7 canonical dataset tags are accepted and reported in `untracked_allergens[]`).
- `city` accepts the 6 supported cities (`Bengaluru`, `Mumbai`, `Delhi`, `Hyderabad`, `Chennai`, `Pune`) plus aliases (`Bangalore`, `Bombay`, `Madras`, `New Delhi`).
- `diet` accepts `"non-veg"` / `"vegetarian"` aliases normalized to canonical enum values.
- `address` is optional (defaults to `City Center, <city>` using verified city centroid coordinates).

**Response (`200 OK`):**
```json
{
  "token": "twg_..."
}
```

### Remote MCP Endpoint: `/mcp` (and `/mcp/`)
- **Transport:** Streamable HTTP (`stateless_http=True`, `json_response=True`, protocol `2025-11-25`). Zero `307` redirects on both `/mcp` and `/mcp/`.
- **Authentication:** `Authorization: Bearer <token>` required on every `POST`, `GET`, and `DELETE`. Missing/invalid/expired/revoked tokens return `401 Unauthorized` + `WWW-Authenticate: Bearer`.
- **DNS Rebinding Protection:** `Host` validated against `ALLOWED_HOSTS`.

---

## 2. MCP Tools (`11 total = 8 required + 3 helpers`)

| Tool | Required Args | Optional Args | Code-Enforced Rules |
| --- | --- | --- | --- |
| `search_restaurants` | — | `query`, `city`, `cuisine`, `veg_only`, `max_price`, `max_price_band`, `min_rating`, `max_eta_minutes`, `min_spice_level`, `max_spice_level`, `include_closed`, `limit` (`1..50`) | `veg_only=true` matches venues with ≥1 compatible veg dish; returns `total_open_in_city`, `eta_minutes`, and `untrusted_vendor_note`. |
| `get_menu` | `restaurant_id` | `query`, `max_price`, `min_spice_level`, `max_spice_level`, `only_safe_for_profile` | Returns all dishes keyed by `id` (`Dxxxx`), including closed venues (`is_open=false` warning, never `404`). |
| `add_to_cart` | `dish_id` | `quantity` (`1..50`), `replace_quantity`, `switch_restaurant` | Enforces `RESTAURANT_CLOSED`, `ALLERGEN_CONFLICT`, `DIET_CONFLICT`, `QUANTITY_LIMIT_EXCEEDED`, `RESTAURANT_CONFLICT`. Guardrails run **before** clearing old cart on switch. |
| `view_cart` | — | — | Server-computed `subtotal_inr`, `total_inr`, `eta_minutes`, `high_value_order`, `budget_warning`. |
| `preview_order` | — | — | Re-checks guardrails, snapshots profile address from DB (**no address arg**), supersedes prior active preview, returns CSPRNG `confirmation_id` (5m TTL, SHA-256 stored at rest). |
| `place_order` | `confirmation_id` | `high_value_confirmed` (`bool`) | Atomic TX checking owner, unconsumed, unexpired, `cart_version`, `address_hash`, open status, live profile diet/allergens, and `> ₹2,000` ack. **No address arg.** |
| `track_order` | — | `order_id` | Owner-only (`ORDER_NOT_FOUND` on cross-user). Advances timestamp-driven lifecycle (`PLACED→ACCEPTED→PREPARING→OUT_FOR_DELIVERY→DELIVERED`). |
| `cancel_order` | `order_id` | `reason` | Owner-only, `FOR UPDATE` advance-then-cancel; permitted in `PLACED`/`ACCEPTED` only. |
| `update_cart_item` *(helper)* | `dish_id`, `quantity` (`0..50`) | — | `0` removes item; `> 0` re-runs guardrails. |
| `remove_from_cart` *(helper)* | `dish_id` | — | Removes dish; resets `carts.restaurant_id` if empty. |
| `clear_cart` *(helper)* | — | — | Clears cart and bumps `carts.version`. |

**Canonical currency & field rule:** Every dish/item uses integer `price` (INR, matching `dishes.json`) alongside `currency: "INR"`.

---

## 3. REST Endpoints

| Method & Path | Auth | Notes |
| --- | --- | --- |
| `GET /healthz` / `GET /readyz` | Public | Liveness / DB `SELECT 1` readiness |
| `POST /api/eval/token` | Public (`60/min`) | Required grader contract |
| `POST /api/auth/signup` | Public (`10/min`) | Sets HttpOnly `SameSite=Lax` cookie + returns token |
| `POST /api/auth/login` | Public (`15/min`) | Constant-work Argon2id check |
| `POST /api/auth/logout` | Bearer / Cookie+CSRF | Revokes token, clears cookie (`204`) |
| `GET /api/auth/me` | Bearer / Cookie | Returns `{user, profile}` |
| `GET /api/v1/profile` · `PATCH /api/v1/profile` | Bearer / Cookie(+CSRF) | Updates address/city/diet/allergens/budget |
| `GET /api/v1/profile/preferences` | Bearer / Cookie | **G2:** Top usuals re-checked against live profile |
| `GET /api/v1/restaurants` · `GET /api/v1/restaurants/{id}/menu` | Optional Auth (`120/min`) | Escaped `ILIKE`, Haversine ETA, closed menu `200` + warning |
| `GET /api/v1/cart` · `POST /api/v1/cart/items` · `PATCH /api/v1/cart/items/{dish_id}` · `DELETE /api/v1/cart/items/{dish_id}` · `DELETE /api/v1/cart` | Bearer / Cookie(+CSRF) | Shared `CartService` + `GuardrailEngine` |
| `POST /api/v1/orders/preview` · `POST /api/v1/orders` · `GET /api/v1/orders` · `GET /api/v1/orders/{id}` · `POST /api/v1/orders/{id}/cancel` | Bearer / Cookie(+CSRF) | Shared `OrderService` |
| `GET /api/v1/orders/{id}/stream` | Bearer / Cookie | **G3:** `fetch`-friendly SSE (`retry: 2000`, 2s tick, max 90s, zero idle DB conn) |
| `POST /api/chat` | Bearer / Cookie(+CSRF, `20/min`) | **M4 / G1:** Streaming Genie SSE (`conversation`, `text_delta`, `tool_call`, `tool_result`, `guardrail_blocked`, `cart_updated`, `restaurant_switch_required`, `confirmation_required`, `order_placed`, `done`, `error` incl. `RATE_LIMITED` / `LLM_TIMEOUT`) |
| `GET /api/v1/conversations` · `GET /api/v1/conversations/{id}` | Bearer / Cookie | Owner-only chat history (`404` on cross-user; includes `pending_switch`) |
| `DELETE /api/v1/conversations/{id}/pending-switch` | Bearer / Cookie(+CSRF) | Zero-token dismissal keeping the current cart (`404` on cross-user) |
| `GET /api/v1/voice/status` | Bearer / Cookie | **Bonus (`FR-BON-001`):** STT capability check (`stt_enabled`, `model`, `max_seconds`, `max_bytes`) |
| `POST /api/v1/voice/transcribe` | Bearer / Cookie(+CSRF, `10/min`, `4 MB` cap) | **Bonus (`FR-BON-001`):** `multipart/form-data` audio → Groq `whisper-large-v3-turbo` RAM-only STT (strict magic bytes, metadata-only audit log) |
| `GET /api/v1/mcp/info` | Bearer / Cookie | Live `/mcp` metadata & 11 tools introspected from `FastMCP` |
| `GET /api/v1/mcp/tokens` · `POST /api/v1/mcp/tokens` · `DELETE /api/v1/mcp/tokens/{id}` | Bearer / Cookie(+CSRF, `10/min` on POST) | Manage revocable personal `mcp` tokens (max 25 active, `1..90` day TTL, shown once, `404` BOLA & refuses revoking `session`/`eval` tokens) |

*(Note: `?token=` query-parameter auth is strictly rejected across all endpoints.)*
