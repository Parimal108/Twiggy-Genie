from __future__ import annotations

from decimal import Decimal

# Indicative per-1M-token USD pricing (snapshot 2026-12) for M6 evaluation reporting.
# Update whenever provider pricing changes; zero claims of exact invoice billing.
PRICING_SNAPSHOT_DATE = "2026-12"

_MODEL_PRICING_PER_1M: dict[str, tuple[Decimal, Decimal]] = {
    "gemini-3.5-flash-lite": (Decimal("0.30"), Decimal("2.50")),
    "gemini-3.1-flash-lite": (Decimal("0.30"), Decimal("2.50")),
    "gemini-3.5-flash": (Decimal("0.30"), Decimal("2.50")),
    "gemini-2.5-flash": (Decimal("0.30"), Decimal("2.50")),
    "gemini-2.0-flash": (Decimal("0.10"), Decimal("0.40")),
    "gemini-1.5-flash": (Decimal("0.075"), Decimal("0.30")),
    "gpt-4o-mini": (Decimal("0.15"), Decimal("0.60")),
    "openai/gpt-oss-120b": (Decimal("0.33"), Decimal("0.71")),
    "openai/gpt-oss-20b": (Decimal("0.17"), Decimal("0.36")),
    "qwen/qwen3.8-27b": (Decimal("0.80"), Decimal("4.00")),
    "llama-3.3-70b-versatile": (Decimal("0.59"), Decimal("0.79")),
    "llama-3.1-8b-instant": (Decimal("0.05"), Decimal("0.08")),
}

_DEFAULT_PRICING = (Decimal("0.30"), Decimal("2.50"))
_ONE_MILLION = Decimal("1000000")


def estimate_cost_usd(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> Decimal:
    """Estimate USD cost for an LLM turn using the snapshot table."""
    key = model.strip().lower()
    in_price, out_price = _MODEL_PRICING_PER_1M.get(key, _DEFAULT_PRICING)
    for prefix, prices in _MODEL_PRICING_PER_1M.items():
        if key.startswith(prefix) or key.endswith(f"/{prefix}"):
            in_price, out_price = prices
            break
    cost = (
        Decimal(max(0, prompt_tokens)) * in_price
        + Decimal(max(0, completion_tokens)) * out_price
    ) / _ONE_MILLION
    return cost.quantize(Decimal("0.000001"))
