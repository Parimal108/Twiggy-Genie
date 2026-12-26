from __future__ import annotations

from pydantic import BaseModel


class VoiceStatusOut(BaseModel):
    stt_enabled: bool
    provider: str = "groq"
    model: str
    max_seconds: int = 30
    max_bytes: int


class VoiceTranscriptOut(BaseModel):
    text: str
    language: str | None = None
    latency_ms: float
