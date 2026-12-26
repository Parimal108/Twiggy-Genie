from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile

from backend.app.core.config import get_settings
from backend.app.core.deps import get_current_user, get_request_id
from backend.app.core.errors import AppError
from backend.app.core.middleware import limiter
from backend.app.db.session import get_session_factory
from backend.app.schemas.auth import AuthenticatedUser
from backend.app.schemas.voice import VoiceStatusOut, VoiceTranscriptOut
from backend.app.services.audit import record_audit
from backend.app.services.voice import transcribe_audio_bytes, validate_audio_upload

router = APIRouter(prefix="/api/v1/voice", tags=["voice"])


@router.get("/status", response_model=VoiceStatusOut)
async def voice_status(
    request: Request,
    _auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> VoiceStatusOut:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    has_key = bool(settings.groq_api_key and settings.groq_api_key.get_secret_value())
    return VoiceStatusOut(
        stt_enabled=bool(settings.voice_stt_enabled and has_key),
        model=settings.voice_stt_model,
        max_bytes=settings.voice_max_bytes,
    )


@router.post("/transcribe", response_model=VoiceTranscriptOut)
@limiter.limit("10/minute")
async def transcribe_voice(
    request: Request,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    audio: Annotated[UploadFile, File(...)],
    language: Annotated[Literal["auto", "en", "hi"], Form()] = "auto",
) -> VoiceTranscriptOut:
    """Transcribe RAM-only audio via Groq whisper-large-v3-turbo (zero audio/transcript storage)."""
    settings = getattr(request.app.state, "settings", None) or get_settings()
    req_id = get_request_id(request)
    try:
        raw_bytes = await audio.read(settings.voice_max_bytes + 1)
    finally:
        await audio.close()

    try:
        validated = validate_audio_upload(
            raw_bytes,
            audio.content_type,
            max_bytes=settings.voice_max_bytes,
        )
    except AppError as exc:
        async with get_session_factory()() as session:
            await record_audit(
                session,
                request_id=req_id,
                actor_user_id=auth_user.user_id,
                event_type="voice.transcribed",
                resource_type="voice",
                resource_id=None,
                outcome="deny",
                reason_code=exc.code,
                metadata={"byte_size": len(raw_bytes)},
            )
            await session.commit()
        raise

    # Perform external STT call with zero DB connection held open.
    try:
        result = await transcribe_audio_bytes(
            validated,
            settings=settings,
            language=language,
        )
    except AppError as exc:
        outcome: Literal["deny", "error"] = (
            "deny" if exc.http_status in {400, 422, 429} else "error"
        )
        async with get_session_factory()() as session:
            await record_audit(
                session,
                request_id=req_id,
                actor_user_id=auth_user.user_id,
                event_type="voice.transcribed",
                resource_type="voice",
                resource_id=None,
                outcome=outcome,
                reason_code=exc.code,
                metadata={
                    "mime_type": validated.mime_type,
                    "byte_size": validated.byte_size,
                    "language_hint": language,
                },
            )
            await session.commit()
        raise

    # Metadata-only audit log — NEVER store audio bytes or raw transcript text!
    async with get_session_factory()() as session:
        await record_audit(
            session,
            request_id=req_id,
            actor_user_id=auth_user.user_id,
            event_type="voice.transcribed",
            resource_type="voice",
            resource_id=None,
            outcome="success",
            metadata={
                "mime_type": validated.mime_type,
                "byte_size": validated.byte_size,
                "language_hint": language,
                "latency_ms": result.latency_ms,
                "model": settings.voice_stt_model,
            },
        )
        await session.commit()

    return VoiceTranscriptOut(
        text=result.text,
        language=result.language,
        latency_ms=result.latency_ms,
    )
