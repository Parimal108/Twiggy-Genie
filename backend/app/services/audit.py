from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.security import redact_dict
from backend.app.db.models import AuditLog

AuditOutcome = Literal["allow", "deny", "success", "error"]


async def record_audit(
    session: AsyncSession,
    *,
    request_id: str,
    event_type: str,
    resource_type: str,
    outcome: AuditOutcome,
    actor_user_id: uuid.UUID | None = None,
    resource_id: str | None = None,
    reason_code: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> None:
    """Append a secret- and PII-redacted audit entry into the current DB session."""
    entry = AuditLog(
        request_id=request_id or "internal",
        actor_user_id=actor_user_id,
        event_type=event_type,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        reason_code=reason_code,
        metadata_json=redact_dict(metadata),
    )
    session.add(entry)
