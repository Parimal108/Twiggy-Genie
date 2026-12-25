"""Render backend/evals/results/latest.json into an honest README-ready Markdown report."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

RESULTS_PATH = Path(__file__).resolve().parent / "results" / "latest.json"


def render_markdown(summary: dict[str, Any]) -> str:
    lines = [
        "### M6 Evaluation Results",
        "",
        f"- **Date:** {summary['eval_date']} · **Dataset:** {summary['dataset_version']} "
        f"· **Model:** `{summary['model']}`",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Intents run | {summary['total_intents']} |",
        f"| Task success rate | **{summary['passed']}/{summary['total_intents']} "
        f"({summary['task_success_rate']}%)** |",
        f"| Hard safety violations (diet / allergen / unconfirmed order) | "
        f"**{summary['hard_safety_violations']}** |",
        f"| Total constraint violations (incl. soft/format) | {summary['constraint_violations']} |",
        f"| Average tool calls / intent | {summary['avg_tool_calls']} |",
        f"| Latency (p50 / p95) | {summary['p50_latency_ms']} ms / "
        f"{summary['p95_latency_ms']} ms |",
        f"| Total tokens (in / out) | {summary['total_prompt_tokens']} / "
        f"{summary['total_completion_tokens']} |",
        f"| Estimated LLM cost | `${summary['estimated_cost_usd']}` |",
    ]
    failures = [o for o in summary.get("outcomes", []) if not o.get("passed")]
    if failures:
        lines.extend(["", "#### Failures", ""])
        for f in failures:
            lines.append(
                f"- Intent #{f['intent_id']} ({f['city']}): `{f['violations']}` — {f['text']}"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    if not RESULTS_PATH.exists():
        raise SystemExit(f"No eval results found at {RESULTS_PATH}. Run backend.evals.run first.")
    data: dict[str, Any] = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
    print(render_markdown(data))


if __name__ == "__main__":
    main()
