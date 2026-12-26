from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from backend.app.core.config import Settings
from backend.app.core.errors import AppError

MIN_AUDIO_BYTES = 1_024
MAX_TRANSCRIPT_CHARS = 2_000
STT_TIMEOUT_SECONDS = 20.0
GROQ_OPENAI_BASE_URL = "https://api.groq.com/openai/v1"

# Concise domain vocabulary hint (<60 tokens, well under Whisper's 224-token prompt cap).
_INDIAN_FOOD_STT_PROMPT = (
    "Twiggy Indian food order in English or Hinglish. "
    "Dishes: biryani, paneer butter masala, kadai paneer, masala dosa, butter chicken, "
    "idli sambar, dal makhani, garlic naan, fried rice, rasmalai, gulab jamun. "
    "Terms: veg, jain, egg, spicy, teekha, peanuts, dairy, gluten, soy, shellfish, rupees."
)

# Restrict ISO BMFF major brands to audio/video containers (blocks iPhone HEIC/AVIF photos!).
_ALLOWED_FTYP_BRANDS = frozenset(
    {
        b"M4A ",
        b"M4B ",
        b"isom",
        b"iso2",
        b"mp41",
        b"mp42",
        b"qt  ",
        b"avc1",
        b"dash",
    }
)

VoiceLanguage = Literal["auto", "en", "hi"]


@dataclass(frozen=True, slots=True)
class ValidatedAudio:
    data: bytes
    filename: str
    mime_type: str
    byte_size: int


@dataclass(frozen=True, slots=True)
class TranscriptResult:
    text: str
    language: str | None
    latency_ms: float


def _strip_mime_params(raw_content_type: str | None) -> str:
    if not raw_content_type:
        return ""
    return raw_content_type.split(";", 1)[0].strip().lower()


def _is_valid_mpeg_audio_sync(data: bytes) -> bool:
    if len(data) < 4:
        return False
    b0, b1 = data[0], data[1]
    # Sync word (11 set bits), valid MPEG version (!= 01), valid layer (!= 00).
    return b0 == 0xFF and (b1 & 0xE0) == 0xE0 and (b1 & 0x18) != 0x08 and (b1 & 0x06) != 0x00


def detect_audio_format(data: bytes) -> tuple[str, str] | None:
    """Sniff audio container strictly from magic bytes (never trusts client MIME or extension)."""
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return ("clip.webm", "audio/webm")
    if data.startswith(b"OggS"):
        return ("clip.ogg", "audio/ogg")
    if data.startswith(b"fLaC"):
        return ("clip.flac", "audio/flac")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ("clip.wav", "audio/wav")
    if data.startswith(b"ID3") or _is_valid_mpeg_audio_sync(data):
        return ("clip.mp3", "audio/mpeg")
    if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in _ALLOWED_FTYP_BRANDS:
        return ("clip.m4a", "audio/mp4")
    return None


def validate_audio_upload(
    raw_bytes: bytes,
    content_type: str | None,
    *,
    max_bytes: int,
) -> ValidatedAudio:
    """Validate uploaded audio strictly in RAM before calling Groq Whisper."""
    _ = _strip_mime_params(content_type)
    size = len(raw_bytes)
    if size < MIN_AUDIO_BYTES:
        raise AppError(
            "AUDIO_TOO_SMALL",
            "Recording is too short or empty. Please speak for at least 1 second.",
            http_status=400,
        )
    if size > max_bytes:
        raise AppError(
            "PAYLOAD_TOO_LARGE",
            f"Audio file exceeds maximum allowed size ({max_bytes // 1024} KB).",
            http_status=413,
        )
    detected = detect_audio_format(raw_bytes)
    if detected is None:
        raise AppError(
            "UNSUPPORTED_AUDIO_TYPE",
            "Unsupported audio format. Please use WebM, Ogg, MP3, WAV, FLAC, or M4A audio.",
            http_status=415,
        )
    filename, mime_type = detected
    return ValidatedAudio(data=raw_bytes, filename=filename, mime_type=mime_type, byte_size=size)


async def transcribe_audio_bytes(
    validated: ValidatedAudio,
    *,
    settings: Settings,
    language: VoiceLanguage = "auto",
) -> TranscriptResult:
    """Transcribe RAM-only audio bytes via Groq whisper-large-v3-turbo."""
    if not settings.voice_stt_enabled:
        raise AppError(
            "VOICE_NOT_CONFIGURED",
            "Voice transcription is disabled on the server.",
            http_status=503,
        )
    key = settings.groq_api_key.get_secret_value() if settings.groq_api_key else ""
    if not key:
        raise AppError(
            "VOICE_NOT_CONFIGURED",
            "GROQ_API_KEY is not configured for voice transcription.",
            http_status=503,
        )

    from openai import APITimeoutError, AsyncOpenAI, RateLimitError

    client = AsyncOpenAI(
        api_key=key,
        base_url=GROQ_OPENAI_BASE_URL,
        timeout=STT_TIMEOUT_SECONDS,
    )
    kwargs: dict[str, Any] = {
        "model": settings.voice_stt_model,
        "file": (validated.filename, validated.data, validated.mime_type),
        "response_format": "verbose_json",
        "temperature": 0.0,
        "prompt": _INDIAN_FOOD_STT_PROMPT,
    }
    if language in {"en", "hi"}:
        kwargs["language"] = language

    started = time.monotonic()
    try:
        resp = await client.audio.transcriptions.create(**kwargs)
    except RateLimitError as exc:
        raise AppError(
            "RATE_LIMITED",
            "Voice transcription rate limit reached. Please wait a moment and try again.",
            http_status=429,
        ) from exc
    except (TimeoutError, httpx.TimeoutException, APITimeoutError) as exc:
        raise AppError(
            "STT_TIMEOUT",
            "Voice transcription timed out. Please try a shorter clip.",
            http_status=504,
        ) from exc
    except Exception as exc:
        raise AppError(
            "STT_PROVIDER_ERROR",
            "Voice transcription failed. Please try again or type your request.",
            http_status=502,
        ) from exc
    finally:
        await client.close()

    latency_ms = round((time.monotonic() - started) * 1000, 1)
    raw_text = str(getattr(resp, "text", "") or "").strip()
    if not raw_text:
        raise AppError(
            "EMPTY_TRANSCRIPT",
            "Could not hear any speech in the recording. Please try again.",
            http_status=422,
        )

    detected_lang_raw = getattr(resp, "language", None)
    detected_lang = str(detected_lang_raw).strip() if detected_lang_raw else None
    text = raw_text[:MAX_TRANSCRIPT_CHARS]
    return TranscriptResult(text=text, language=detected_lang, latency_ms=latency_ms)
