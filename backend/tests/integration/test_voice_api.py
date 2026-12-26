from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport
from pydantic import SecretStr
from sqlalchemy import delete, select

from backend.app.core.config import Settings, get_settings
from backend.app.core.middleware import limiter
from backend.app.core.security import sha256_hex
from backend.app.db.models import AuditLog, AuthToken, User, UserProfile
from backend.app.db.session import dispose_engine, get_session_factory
from backend.app.main import create_app
from backend.app.services.voice import TranscriptResult


def _fake_webm(size: int = 2048) -> bytes:
    return b"\x1a\x45\xdf\xa3" + (b"\x01" * (size - 4))


@pytest.mark.asyncio
async def test_voice_api_auth_csrf_limits_and_metadata_only_audit() -> None:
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
        groq_api_key=SecretStr("test-groq-key-placeholder"),
        voice_stt_enabled=True,
    )
    app = create_app(test_cfg)
    transport = ASGITransport(app=app)
    token = ""
    user_id = None

    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:5173") as c:
            # Unauthenticated -> 401
            assert (await c.get("/api/v1/voice/status")).status_code == 401
            assert (
                await c.post(
                    "/api/v1/voice/transcribe",
                    files={"audio": ("clip.webm", _fake_webm(), "audio/webm")},
                )
            ).status_code == 401

            tok_r = await c.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
            )
            assert tok_r.status_code == 200
            token = str(tok_r.json()["token"])

            # Status check with Bearer token
            st = await c.get(
                "/api/v1/voice/status", headers={"Authorization": f"Bearer {token}"}
            )
            assert st.status_code == 200
            assert st.json()["stt_enabled"] is True
            assert st.json()["model"] == "whisper-large-v3-turbo"

            # Cross-origin cookie multipart upload -> CSRF 403
            c.cookies.set("twiggy_session", token)
            csrf_bad = await c.post(
                "/api/v1/voice/transcribe",
                headers={"Origin": "https://evil.example.com"},
                files={"audio": ("clip.webm", _fake_webm(), "audio/webm")},
            )
            assert csrf_bad.status_code == 403
            assert csrf_bad.json()["error"]["code"] == "CSRF_ORIGIN_REJECTED"

            # Non-voice REST endpoint STILL rejects multipart/form-data!
            cart_mp = await c.post(
                "/api/v1/cart/items",
                headers={"Origin": "http://localhost:5173"},
                files={"dish_id": (None, "D0001")},
            )
            assert cart_mp.status_code == 403
            assert cart_mp.json()["error"]["code"] == "CSRF_CONTENT_TYPE_REJECTED"

            # Non-voice REST endpoint STILL caps body at 100 KB!
            big_rest = await c.post(
                "/api/v1/cart/items",
                headers={"Origin": "http://localhost:5173", "Content-Type": "application/json"},
                content=b"{" + b" " * (110 * 1024) + b"}",
            )
            assert big_rest.status_code == 413

            # Same-origin cookie multipart upload >100 KB succeeds & never logs transcript!
            secret_transcript = "allergic to peanuts send butter paneer under 400"
            mocked_res = TranscriptResult(
                text=secret_transcript, language="english", latency_ms=123.4
            )
            with patch(
                "backend.app.routers.voice.transcribe_audio_bytes",
                new=AsyncMock(return_value=mocked_res),
            ):
                ok = await c.post(
                    "/api/v1/voice/transcribe",
                    headers={"Origin": "http://localhost:5173"},
                    files={"audio": ("clip.webm", _fake_webm(150_000), "audio/webm;codecs=opus")},
                    data={"language": "auto"},
                )
            assert ok.status_code == 200
            body = ok.json()
            assert body["text"] == secret_transcript
            assert body["language"] == "english"
            assert body["latency_ms"] == 123.4

            # Spoofed file returns 415 and writes outcome='deny' audit row.
            bad_file = await c.post(
                "/api/v1/voice/transcribe",
                headers={"Origin": "http://localhost:5173"},
                files={"audio": ("fake.mp3", b"<html>nope</html>" * 100, "audio/mpeg")},
            )
            assert bad_file.status_code == 415
            assert bad_file.json()["error"]["code"] == "UNSUPPORTED_AUDIO_TYPE"

        async with get_session_factory()() as s:
            user_id = (
                await s.execute(
                    select(AuthToken.user_id).where(AuthToken.token_hash == sha256_hex(token))
                )
            ).scalar_one()
            audits = list(
                (
                    await s.execute(
                        select(AuditLog).where(
                            AuditLog.actor_user_id == user_id,
                            AuditLog.event_type == "voice.transcribed",
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(audits) == 2
            outcomes = {a.outcome for a in audits}
            assert outcomes == {"success", "deny"}
            for row in audits:
                assert secret_transcript not in str(row.metadata_json)
    finally:
        if token:
            async with get_session_factory()() as s:
                uid = user_id or (
                    await s.execute(
                        select(AuthToken.user_id).where(AuthToken.token_hash == sha256_hex(token))
                    )
                ).scalar_one_or_none()
                if uid is not None:
                    await s.execute(delete(AuditLog).where(AuditLog.actor_user_id == uid))
                    await s.execute(delete(AuthToken).where(AuthToken.user_id == uid))
                    await s.execute(delete(UserProfile).where(UserProfile.user_id == uid))
                    await s.execute(delete(User).where(User.id == uid))
                    await s.commit()
        await dispose_engine()
