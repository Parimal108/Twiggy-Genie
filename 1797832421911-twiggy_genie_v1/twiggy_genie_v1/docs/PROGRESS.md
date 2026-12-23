# Progress Log — Twiggy Genie

## Current Phase
- **Phase 1: UNDERSTAND** — Completed (`docs/REQUIREMENTS.md` created). **STOPPED awaiting user approval and answers to open questions before Phase 2.**

## Decisions Made
- **2026-12-23:** Treated `README.md` (lines 1–96) and its referenced files (`restaurants.json`, `restaurants.csv`, `dishes.json`, `dishes.csv`, `intents.json`) as the single source of truth.
- **2026-12-23:** Placed `docs/` alongside `README.md` at `d:\PD Projects\1797832421911-twiggy_genie_v1\twiggy_genie_v1\docs\` pending user confirmation of final repo root path.
- **2026-12-23:** No application code written in Phase 1.

## Findings Verified Directly From Dataset
- 120 restaurants (`R001`–`R120`), 20 per city across 6 cities; 9 closed (`is_open: false`: `R013`, `R026`, `R039`, `R052`, `R065`, `R078`, `R091`, `R104`, `R117`); 12 open restaurants have overnight `open_hours` (`18:00-02:00`).
- 3,000 dishes (`D0001`–`D3000`), 25 per restaurant; 0 duplicate IDs, 0 orphan dishes, 0 null/empty fields; 0 CSV-vs-JSON mismatches.
- `veg_type`: `veg` (2032), `nonveg` (775), `egg` (193); `jain_friendly`: `true` (768, all `veg`, 0 with `egg`/`shellfish` allergens).
- `allergens`: `dairy` (860), `gluten` (732), `soy` (375), `peanut` (372), `tree_nut` (348), `egg` (255), `shellfish` (191). 0 dish-name-vs-allergen contradictions found.
- `spice_level` actual range is `0`–`5` (README says `1`–`5`); `price_band` actual range is `1`–`3` (README says `1`–`4`).
- 739 duplicate `(restaurant_id, name)` dish pairs exist — dish `id` must always be canonical key.
- 8 restaurants contain prompt-injection text in `description` (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`). 0 suspicious dish names; 0 control/non-ASCII chars in JSON files.
- `intents.json` has 40 items (13 distinct texts). Intent #6 refers to `"Spice House 7"` while `R007` is `"Dosa Junction 7"`. Several city/constraint combinations have 0 open matching dishes (e.g., veg soy-free Chinese in all 6 cities, Paneer Biryani in Pune, Chicken Biryani in Delhi/Pune, dessert ≤ ₹150 tree_nut-free in Mumbai/Hyderabad/Chennai, Egg Fried Rice in Hyderabad).

## Open Issues / Blockers for Phase 2
- Awaiting user answers to Questions 1–7 in `docs/REQUIREMENTS.md` (tech stack, LLM provider, repo location, hosting target, `open_hours` vs `is_open`, diet & >₹2,000 rules, pricing/cart/ETA/MCP tool semantics, cancellation & simulator timing, confirmation TTL & `/api/eval/token` policy, G2/G3/Bonus scope).
