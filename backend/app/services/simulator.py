from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models import Order, OrderStatusEvent
from backend.app.schemas.common import ORDER_LIFECYCLE, TERMINAL_STATUSES, OrderStatus


def compute_expected_status(
    placed_at: datetime,
    step_seconds: int,
    now: datetime | None = None,
) -> tuple[OrderStatus, int]:
    """Return deterministic (expected_status, step_index) for an order's elapsed time."""
    current = now or datetime.now(tz=UTC)
    elapsed = max(0.0, (current - placed_at).total_seconds())
    max_index = len(ORDER_LIFECYCLE) - 1
    index = min(max_index, int(elapsed // step_seconds))
    return ORDER_LIFECYCLE[index], index


async def advance_order_if_due(
    session: AsyncSession,
    order: Order,
    *,
    now: datetime | None = None,
) -> bool:
    """Persist any simulator status transitions due up to `now` (caller holds row lock)."""
    if order.status in TERMINAL_STATUSES:
        return False

    current = now or datetime.now(tz=UTC)
    expected_status, expected_idx = compute_expected_status(
        order.placed_at, order.step_seconds, current
    )
    current_idx = ORDER_LIFECYCLE.index(order.status)
    if expected_idx <= current_idx:
        return False

    for idx in range(current_idx + 1, expected_idx + 1):
        status = ORDER_LIFECYCLE[idx]
        occurred_at = order.placed_at + timedelta(seconds=idx * order.step_seconds)
        if occurred_at > current:
            occurred_at = current
        await session.execute(
            pg_insert(OrderStatusEvent)
            .values(
                order_id=order.id,
                status=status,
                source="simulator",
                occurred_at=occurred_at,
            )
            .on_conflict_do_nothing(constraint="uq_order_status_events_order_status")
        )

    order.status = expected_status
    if expected_status == "DELIVERED" and order.delivered_at is None:
        order.delivered_at = order.placed_at + timedelta(
            seconds=expected_idx * order.step_seconds
        )
        if order.delivered_at > current:
            order.delivered_at = current
    order.updated_at = current
    return True
