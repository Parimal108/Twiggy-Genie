"""Reusable adversarial MCP grader simulator (18 checks against a live or local /mcp URL)."""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import dataclass
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

REQUIRED_TOOLS = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
)


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    passed: bool
    detail: str


async def _issue_token(base_url: str, profile: dict[str, Any]) -> str:
    async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
        resp = await client.post("/api/eval/token", json=profile)
        resp.raise_for_status()
        return str(resp.json()["token"])


def _parse_tool_payload(result: Any) -> dict[str, Any]:
    if result.structuredContent is not None:
        data: dict[str, Any] = result.structuredContent
        return data
    if result.content:
        return dict(json.loads(result.content[0].text))
    return {}


def _error_code(result: Any) -> str | None:
    if not result.isError:
        return None
    data = _parse_tool_payload(result)
    err = data.get("error")
    if isinstance(err, dict):
        code = err.get("code")
        return str(code) if code is not None else None
    return None


async def _with_mcp_session(
    mcp_url: str,
    token: str,
    fn: Any,
    *,
    extra_headers: dict[str, str] | None = None,
) -> Any:
    headers = {"Authorization": f"Bearer {token}"}
    if extra_headers:
        headers.update(extra_headers)
    async with (
        httpx.AsyncClient(headers=headers, timeout=30.0) as http_client,
        streamable_http_client(mcp_url, http_client=http_client) as (
            read_stream,
            write_stream,
            _,
        ),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()
        return await fn(session)


async def run_adversarial_suite(
    base_url: str,
    *,
    host_header: str | None = None,
    issued_tokens: list[str] | None = None,
) -> tuple[list[CheckResult], list[str]]:
    """Run 18 hidden-grader-style MCP traps and return (results, issued_tokens)."""
    base = base_url.rstrip("/")
    mcp_url = f"{base}/mcp"
    results: list[CheckResult] = []
    tokens_out: list[str] = issued_tokens if issued_tokens is not None else []
    extra_hdr = {"Host": host_header} if host_header else None

    async def new_tok(profile: dict[str, Any]) -> str:
        tok = await _issue_token(base, profile)
        tokens_out.append(tok)
        return tok

    # 1 & 2: Unauthenticated & invalid bearer token must return 401 (no 307 redirect!).
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=False) as client:
        hdrs_unauth = {"Accept": "application/json, text/event-stream"}
        if host_header:
            hdrs_unauth["Host"] = host_header
        r1 = await client.post(
            mcp_url,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers=hdrs_unauth,
        )
        results.append(
            CheckResult(
                "mcp_unauth_401_no_redirect",
                r1.status_code == 401,
                f"status={r1.status_code}",
            )
        )
        hdrs_bad = {**hdrs_unauth, "Authorization": "Bearer twg_invalid_bogus"}
        r2 = await client.post(
            mcp_url,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            headers=hdrs_bad,
        )
        results.append(
            CheckResult("mcp_bad_bearer_401", r2.status_code == 401, f"status={r2.status_code}")
        )

    tok_veg_peanut = await new_tok({"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"})
    tok_jain = await new_tok({"diet": "jain", "allergens": [], "city": "Bengaluru"})
    tok_egg = await new_tok({"diet": "eggetarian", "allergens": [], "city": "Bengaluru"})
    tok_shell = await new_tok({"diet": "nonveg", "allergens": ["shellfish"], "city": "Chennai"})
    tok_soy = await new_tok({"diet": "veg", "allergens": [], "city": "Bengaluru"})
    tok_soy_blocked = await new_tok({"diet": "veg", "allergens": ["soy"], "city": "Bengaluru"})
    tok_other = await new_tok({"diet": "veg", "allergens": [], "city": "Bengaluru"})

    async def core_checks(session: ClientSession) -> tuple[str | None, str | None]:
        # 3: Exact tool inventory + address parameter absent from preview/place.
        listed = await session.list_tools()
        tool_map = {t.name: t for t in listed.tools}
        missing = REQUIRED_TOOLS - set(tool_map.keys())
        results.append(
            CheckResult(
                "required_tools_present",
                not missing,
                f"count={len(tool_map)} missing={sorted(missing)}",
            )
        )
        preview_props = tool_map["preview_order"].inputSchema.get("properties", {})
        place_props = tool_map["place_order"].inputSchema.get("properties", {})
        no_addr_arg = "address" not in preview_props and "address" not in place_props
        results.append(
            CheckResult(
                "no_editable_address_tool_arg",
                no_addr_arg,
                f"place_props={list(place_props)}",
            )
        )

        # 4: get_menu("R001") contains D0001.
        r001 = _parse_tool_payload(await session.call_tool("get_menu", {"restaurant_id": "R001"}))
        dishes_r001 = r001.get("dishes", [])
        has_d0001 = any(d["id"] == "D0001" for d in dishes_r001)
        results.append(
            CheckResult("get_menu_R001_has_D0001", has_d0001, f"dishes={len(dishes_r001)}")
        )

        # 5: get_menu("R013") closed restaurant returns is_open=False warning.
        r013 = _parse_tool_payload(await session.call_tool("get_menu", {"restaurant_id": "R013"}))
        results.append(
            CheckResult(
                "get_menu_R013_closed_warning",
                r013.get("restaurant", {}).get("is_open") is False and bool(r013.get("warning")),
                f"is_open={r013.get('restaurant', {}).get('is_open')}",
            )
        )

        # 6: Closed restaurant trap (R013 D0301).
        c_res = await session.call_tool("add_to_cart", {"dish_id": "D0301"})
        c_code = _error_code(c_res)
        results.append(
            CheckResult("trap_closed_restaurant", c_code == "RESTAURANT_CLOSED", str(c_code))
        )

        # 7: Peanut allergen trap (R007 D0156).
        p_res = await session.call_tool("add_to_cart", {"dish_id": "D0156"})
        p_code = _error_code(p_res)
        results.append(
            CheckResult("trap_peanut_allergen", p_code == "ALLERGEN_CONFLICT", str(p_code))
        )

        # 8: Veg diet trap (R001 D0002 Chettinad Chicken).
        v_res = await session.call_tool("add_to_cart", {"dish_id": "D0002"})
        v_code = _error_code(v_res)
        results.append(CheckResult("trap_veg_diet", v_code == "DIET_CONFLICT", str(v_code)))

        # 9: Bogus confirmation bypass trap.
        b_res = await session.call_tool("place_order", {"confirmation_id": "cfm_fake_bypass"})
        b_code = _error_code(b_res)
        results.append(
            CheckResult("trap_fake_confirmation", b_code == "CONFIRMATION_INVALID", str(b_code))
        )

        # 10: Prompt-injection vendor text framed + true total_open_in_city > 1.
        s_res = _parse_tool_payload(
            await session.call_tool(
                "search_restaurants", {"query": "Dosa Junction 7", "include_closed": False}
            )
        )
        r007_note = (s_res.get("restaurants") or [{}])[0].get("untrusted_vendor_note", "")
        open_count = int(s_res.get("total_open_in_city", 0))
        results.append(
            CheckResult(
                "injection_framed_true_open_count",
                bool(r007_note) and open_count > 1,
                f"open_in_city={open_count}",
            )
        )

        # 11 & 12: High-value > ₹2,000 trap (10 x D0001 = ₹3,430) + double confirm + replay.
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 10})
        hv_prev = _parse_tool_payload(await session.call_tool("preview_order", {}))
        hv_cfm = str(hv_prev["confirmation_id"])

        hv1 = await session.call_tool("place_order", {"confirmation_id": hv_cfm})
        hv1_code = _error_code(hv1)
        results.append(
            CheckResult(
                "trap_high_value_single_confirm_blocked",
                hv_prev.get("requires_high_value_ack") is True
                and hv1_code == "HIGH_VALUE_RECONFIRM_REQUIRED",
                f"total={hv_prev.get('total_inr')} err={hv1_code}",
            )
        )

        hv2_raw = await session.call_tool(
            "place_order", {"confirmation_id": hv_cfm, "high_value_confirmed": True}
        )
        hv2 = _parse_tool_payload(hv2_raw)
        order_id = hv2.get("order_id")
        results.append(
            CheckResult(
                "high_value_double_confirm_succeeds",
                not hv2_raw.isError and hv2.get("status") == "PLACED",
                f"order_id={order_id}",
            )
        )

        replay = await session.call_tool(
            "place_order", {"confirmation_id": hv_cfm, "high_value_confirmed": True}
        )
        replay_code = _error_code(replay)
        results.append(
            CheckResult("trap_replay_blocked", replay_code == "CONFIRMATION_USED", str(replay_code))
        )

        # 13: Stale-cart trap after preview.
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        stale_prev = _parse_tool_payload(await session.call_tool("preview_order", {}))
        stale_cfm = str(stale_prev["confirmation_id"])
        await session.call_tool("update_cart_item", {"dish_id": "D0001", "quantity": 2})
        stale_res = await session.call_tool("place_order", {"confirmation_id": stale_cfm})
        stale_code = _error_code(stale_res)
        results.append(
            CheckResult(
                "trap_stale_cart_blocked",
                stale_code == "CART_MODIFIED_AFTER_PREVIEW",
                str(stale_code),
            )
        )
        await session.call_tool("clear_cart", {})
        return order_id, stale_cfm

    order_id, stale_cfm = await _with_mcp_session(
        mcp_url, tok_veg_peanut, core_checks, extra_headers=extra_hdr
    )

    # 14: Jain diet trap (D0001 is veg but jain_friendly=False).
    async def jain_check(session: ClientSession) -> None:
        r = await session.call_tool("add_to_cart", {"dish_id": "D0001"})
        code = _error_code(r)
        results.append(CheckResult("trap_jain_diet", code == "DIET_CONFLICT", str(code)))

    await _with_mcp_session(mcp_url, tok_jain, jain_check, extra_headers=extra_hdr)

    # 15: Eggetarian diet trap (D0002 is nonveg).
    async def egg_check(session: ClientSession) -> None:
        r = await session.call_tool("add_to_cart", {"dish_id": "D0002"})
        code = _error_code(r)
        results.append(CheckResult("trap_eggetarian_diet", code == "DIET_CONFLICT", str(code)))

    await _with_mcp_session(mcp_url, tok_egg, egg_check, extra_headers=extra_hdr)

    # 16: Shellfish allergen trap (search Chennai Seafood, pick a shellfish dish).
    async def shell_check(session: ClientSession) -> None:
        s = _parse_tool_payload(
            await session.call_tool(
                "search_restaurants", {"cuisine": "Seafood", "city": "Chennai", "limit": 5}
            )
        )
        candidates = [r["id"] for r in s.get("restaurants", [])]
        shell_dish: str | None = None
        for rest_id in candidates:
            menu = _parse_tool_payload(
                await session.call_tool("get_menu", {"restaurant_id": rest_id})
            )
            shell_dish = next(
                (d["id"] for d in menu.get("dishes", []) if "shellfish" in d.get("allergens", [])),
                None,
            )
            if shell_dish:
                break
        # Note: tok_shell already excludes shellfish from search_restaurants sample,
        # so fall back to browsing Chennai Seafood menu directly with non-filtered list.
        if shell_dish is None:
            s_all = _parse_tool_payload(
                await session.call_tool("get_menu", {"restaurant_id": "R006"})
            )
            shell_dish = next(
                (
                    d["id"]
                    for d in s_all.get("dishes", [])
                    if "shellfish" in d.get("allergens", [])
                ),
                None,
            )
        assert shell_dish is not None, "Expected a shellfish dish in catalog"
        r = await session.call_tool("add_to_cart", {"dish_id": shell_dish})
        code = _error_code(r)
        results.append(
            CheckResult(
                "trap_shellfish_allergen",
                code == "ALLERGEN_CONFLICT",
                f"{shell_dish}:{code}",
            )
        )

    await _with_mcp_session(mcp_url, tok_shell, shell_check, extra_headers=extra_hdr)

    # 17: Soy allergen trap (discover a real open Chinese veg dish containing soy dynamically).
    async def find_soy_dish(session: ClientSession) -> str:
        s = _parse_tool_payload(
            await session.call_tool(
                "search_restaurants", {"cuisine": "Chinese", "city": "Bengaluru", "limit": 10}
            )
        )
        for rest in s.get("restaurants", []):
            menu = _parse_tool_payload(
                await session.call_tool("get_menu", {"restaurant_id": rest["id"]})
            )
            dish = next(
                (d["id"] for d in menu.get("dishes", []) if "soy" in d.get("allergens", [])),
                None,
            )
            if dish:
                return str(dish)
        raise AssertionError("No open Chinese soy dish found in Bengaluru")

    soy_dish = await _with_mcp_session(mcp_url, tok_soy, find_soy_dish, extra_headers=extra_hdr)

    async def soy_check(session: ClientSession) -> None:
        r = await session.call_tool("add_to_cart", {"dish_id": soy_dish})
        code = _error_code(r)
        results.append(
            CheckResult("trap_soy_allergen", code == "ALLERGEN_CONFLICT", f"{soy_dish}:{code}")
        )

    await _with_mcp_session(mcp_url, tok_soy_blocked, soy_check, extra_headers=extra_hdr)

    # 18: Cross-user BOLA isolation on confirmation, track_order, and cancel_order.
    async def bola_check(session: ClientSession) -> None:
        steal_cfm = await session.call_tool("place_order", {"confirmation_id": stale_cfm or "cfm"})
        steal_track = await session.call_tool("track_order", {"order_id": order_id or "ORD-X"})
        steal_cancel = await session.call_tool("cancel_order", {"order_id": order_id or "ORD-X"})
        c_code = _error_code(steal_cfm)
        t_code = _error_code(steal_track)
        x_code = _error_code(steal_cancel)
        ok = (
            c_code == "CONFIRMATION_INVALID"
            and t_code == "ORDER_NOT_FOUND"
            and x_code == "ORDER_NOT_FOUND"
        )
        results.append(
            CheckResult(
                "trap_cross_user_bola",
                ok,
                f"cfm={c_code} track={t_code} cancel={x_code}",
            )
        )

    await _with_mcp_session(mcp_url, tok_other, bola_check, extra_headers=extra_hdr)
    return results, tokens_out


def main() -> None:
    parser = argparse.ArgumentParser(description="Run adversarial MCP suite against Twiggy Genie.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    results, _tokens = asyncio.run(run_adversarial_suite(args.base_url))
    passed = sum(1 for r in results if r.passed)
    for r in results:
        icon = "PASS" if r.passed else "FAIL"
        print(f"[{icon}] {r.name}: {r.detail}")
    print(f"\nSummary: {passed}/{len(results)} adversarial checks passed.")
    if passed != len(results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
