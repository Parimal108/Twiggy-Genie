from __future__ import annotations

import uuid

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import delete, select

from backend.app.core.config import Settings, get_settings
from backend.app.core.middleware import limiter
from backend.app.core.security import sha256_hex
from backend.app.db.models import AuditLog, AuthToken, User, UserProfile
from backend.app.db.session import dispose_engine, get_session_factory
from backend.app.main import create_app


@pytest.mark.asyncio
async def test_mcp_portal_info_token_lifecycle_cap_and_bola() -> None:
    base_cfg = get_settings()
    limiter.reset()
    test_cfg = Settings(
        env="test",
        is_serverless=False,
        database_url=base_cfg.database_url,
        database_url_direct=base_cfg.database_url_direct,
        allowed_origins="http://localhost:5173",
        allowed_hosts="127.0.0.1:*,localhost:*",
        app_secret_key=base_cfg.app_secret_key,
    )
    app = create_app(test_cfg)
    transport = ASGITransport(app=app)
    tokens_to_clean: list[str] = []

    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:5173") as c:
            # Unauth -> 401
            assert (await c.get("/api/v1/mcp/info")).status_code == 401
            assert (await c.get("/api/v1/mcp/tokens")).status_code == 401
            assert (await c.post("/api/v1/mcp/tokens", json={"label": "x"})).status_code == 401

            # Create regular user A & user B via signup so session token_type='session'
            email_a = f"mcp-a-{uuid.uuid4().hex[:8]}@test.local"
            email_b = f"mcp-b-{uuid.uuid4().hex[:8]}@test.local"
            ra = await c.post(
                "/api/auth/signup",
                json={
                    "email": email_a,
                    "password": "StrongPassword!123",
                    "city": "Bengaluru",
                    "diet": "veg",
                    "allergens": ["peanut"],
                    "default_budget_inr": 500,
                },
            )
            rb = await c.post(
                "/api/auth/signup",
                json={
                    "email": email_b,
                    "password": "StrongPassword!123",
                    "city": "Mumbai",
                    "diet": "veg",
                    "allergens": [],
                    "default_budget_inr": 500,
                },
            )
            assert ra.status_code == 201 and rb.status_code == 201
            sess_a = str(ra.json()["token"])
            sess_b = str(rb.json()["token"])
            tokens_to_clean.extend([sess_a, sess_b])
            hdr_a = {"Authorization": f"Bearer {sess_a}"}
            hdr_b = {"Authorization": f"Bearer {sess_b}"}

            # Live tool catalog returns all 11 registered FastMCP tools
            info = await c.get("/api/v1/mcp/info", headers=hdr_a)
            assert info.status_code == 200
            info_body = info.json()
            assert info_body["max_active_tokens"] == 25
            assert len(info_body["tools"]) == 11
            assert sum(1 for t in info_body["tools"] if t["required_by_spec"]) == 8

            # Issue personal MCP token
            issued_r = await c.post(
                "/api/v1/mcp/tokens",
                headers=hdr_a,
                json={"label": "Cursor Laptop", "expires_in_days": 30},
            )
            assert issued_r.status_code == 201
            created = issued_r.json()
            raw_mcp = str(created["token"])
            tok_id = str(created["metadata"]["id"])
            assert raw_mcp.startswith("twg_")
            assert created["metadata"]["label"] == "Cursor Laptop"

            # List NEVER exposes raw token or hash
            listed = await c.get("/api/v1/mcp/tokens", headers=hdr_a)
            assert listed.status_code == 200
            assert raw_mcp not in listed.text
            assert sha256_hex(raw_mcp) not in listed.text
            assert len(listed.json()) == 1

            # User B cannot revoke User A's token (BOLA 404)
            assert (
                await c.delete(f"/api/v1/mcp/tokens/{tok_id}", headers=hdr_b)
            ).status_code == 404

            # Cannot revoke a browser 'session' token via the MCP token endpoint
            async with get_session_factory()() as s:
                sess_row = (
                    await s.execute(
                        select(AuthToken).where(AuthToken.token_hash == sha256_hex(sess_a))
                    )
                ).scalar_one()
                sess_id = str(sess_row.id)
            assert (
                await c.delete(f"/api/v1/mcp/tokens/{sess_id}", headers=hdr_a)
            ).status_code == 404

            # Revoke MCP token -> immediately disappears, browser session stays valid!
            assert (
                await c.delete(f"/api/v1/mcp/tokens/{tok_id}", headers=hdr_a)
            ).status_code == 204
            assert (await c.get("/api/v1/mcp/tokens", headers=hdr_a)).json() == []
            assert (await c.get("/api/auth/me", headers=hdr_a)).status_code == 200

            # Enforces 25 active token cap cleanly -> 409 TOO_MANY_MCP_TOKENS
            limiter.reset()
            for idx in range(25):
                if idx % 9 == 0:
                    limiter.reset()
                r_tok = await c.post(
                    "/api/v1/mcp/tokens",
                    headers=hdr_a,
                    json={"label": f"t-{idx}", "expires_in_days": 7},
                )
                assert r_tok.status_code == 201
            cap = await c.post(
                "/api/v1/mcp/tokens",
                headers=hdr_a,
                json={"label": "overflow", "expires_in_days": 7},
            )
            assert cap.status_code == 409
            assert cap.json()["error"]["code"] == "TOO_MANY_MCP_TOKENS"

            # Verify eval user TTL is capped to eval_token_ttl_seconds
            ev_tok = (
                await c.post(
                    "/api/eval/token",
                    json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
                )
            ).json()["token"]
            tokens_to_clean.append(ev_tok)
            ev_mcp = await c.post(
                "/api/v1/mcp/tokens",
                headers={"Authorization": f"Bearer {ev_tok}"},
                json={"label": "eval-mcp", "expires_in_days": 90},
            )
            assert ev_mcp.status_code == 201
            async with get_session_factory()() as s:
                ev_row = (
                    await s.execute(
                        select(AuthToken).where(
                            AuthToken.id == uuid.UUID(str(ev_mcp.json()["metadata"]["id"]))
                        )
                    )
                ).scalar_one()
                ttl = (ev_row.expires_at - ev_row.created_at).total_seconds()
                assert ttl <= test_cfg.eval_token_ttl_seconds + 5

                # Audit logs must never contain raw MCP token
                uid_a = (
                    await s.execute(
                        select(AuthToken.user_id).where(AuthToken.token_hash == sha256_hex(sess_a))
                    )
                ).scalar_one()
                audits = list(
                    (
                        await s.execute(
                            select(AuditLog).where(
                                AuditLog.actor_user_id == uid_a,
                                AuditLog.event_type.like("mcp_token.%"),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert any(a.event_type == "mcp_token.created" for a in audits)
                assert any(a.event_type == "mcp_token.revoked" for a in audits)
                for row in audits:
                    assert raw_mcp not in str(row.metadata_json)
    finally:
        if tokens_to_clean:
            hashes = [sha256_hex(t) for t in tokens_to_clean]
            async with get_session_factory()() as s:
                uids = list(
                    (
                        await s.execute(
                            select(AuthToken.user_id).where(AuthToken.token_hash.in_(hashes))
                        )
                    )
                    .scalars()
                    .all()
                )
                if uids:
                    await s.execute(delete(AuditLog).where(AuditLog.actor_user_id.in_(uids)))
                    await s.execute(delete(AuthToken).where(AuthToken.user_id.in_(uids)))
                    await s.execute(delete(UserProfile).where(UserProfile.user_id.in_(uids)))
                    await s.execute(delete(User).where(User.id.in_(uids)))
                    await s.commit()
        await dispose_engine()
