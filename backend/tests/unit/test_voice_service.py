from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import SecretStr

from backend.app.core.config import Settings
from backend.app.core.errors import AppError
from backend.app.services.voice import (
    MAX_TRANSCRIPT_CHARS,
    detect_audio_format,
    transcribe_audio_bytes,
    validate_audio_upload,
)


def _pad(header: bytes, size: int = 2048) -> bytes:
    return header + (b"\x00" * max(0, size - len(header)))


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (_pad(b"\x1a\x45\xdf\xa3"), ("clip.webm", "audio/webm")),
        (_pad(b"OggS"), ("clip.ogg", "audio/ogg")),
        (_pad(b"fLaC"), ("clip.flac", "audio/flac")),
        (_pad(b"RIFF\x24\x00\x00\x00WAVE"), ("clip.wav", "audio/wav")),
        (_pad(b"ID3\x04\x00"), ("clip.mp3", "audio/mpeg")),
        (_pad(b"\xff\xfb\x90\x00"), ("clip.mp3", "audio/mpeg")),
        (_pad(b"\x00\x00\x00\x18ftypM4A "), ("clip.m4a", "audio/mp4")),
        (_pad(b"\x00\x00\x00\x18ftypisom"), ("clip.m4a", "audio/mp4")),
        # Spoofed/non-audio files MUST be rejected:
        (_pad(b"\x00\x00\x00\x18ftypheic"), None),
        (_pad(b"\x00\x00\x00\x18ftypavif"), None),
        (_pad(b"\x89PNG\r\n\x1a\n"), None),
        (_pad(b"not audio at all"), None),
        (_pad(b"%PDF-1.7"), None),
        # Invalid MPEG version (01) and layer (00):
        (_pad(b"\xff\xe8\x00\x00"), None),
        (_pad(b"\xff\xf0\x00\x00"), None),
    ],
)
def test_detect_audio_format_strict_magic_bytes(
    payload: bytes, expected: tuple[str, str] | None
) -> None:
    assert detect_audio_format(payload) == expected


def test_validate_audio_upload_limits_and_codec_stripping() -> None:
    valid = validate_audio_upload(
        _pad(b"\x1a\x45\xdf\xa3", 2048),
        "audio/webm;codecs=opus",
        max_bytes=50_000,
    )
    assert valid.filename == "clip.webm" and valid.mime_type == "audio/webm"
    assert valid.byte_size == 2048

    with pytest.raises(AppError) as too_small:
        validate_audio_upload(b"\x1a\x45\xdf\xa3" + b"\x00" * 50, "audio/webm", max_bytes=50_000)
    assert too_small.value.code == "AUDIO_TOO_SMALL" and too_small.value.http_status == 400

    with pytest.raises(AppError) as too_large:
        validate_audio_upload(_pad(b"\x1a\x45\xdf\xa3", 51_000), "audio/webm", max_bytes=50_000)
    assert too_large.value.code == "PAYLOAD_TOO_LARGE" and too_large.value.http_status == 413

    with pytest.raises(AppError) as spoofed:
        validate_audio_upload(_pad(b"<html>fake mp3</html>", 2048), "audio/mpeg", max_bytes=50_000)
    assert spoofed.value.code == "UNSUPPORTED_AUDIO_TYPE" and spoofed.value.http_status == 415


@pytest.mark.asyncio
async def test_transcribe_audio_bytes_mapping_and_truncation() -> None:
    validated = validate_audio_upload(
        _pad(b"\x1a\x45\xdf\xa3", 2048), "audio/webm", max_bytes=50_000
    )

    with pytest.raises(AppError) as disabled:
        await transcribe_audio_bytes(
            validated, settings=Settings(voice_stt_enabled=False, groq_api_key=SecretStr("k"))
        )
    assert disabled.value.http_status == 503 and disabled.value.code == "VOICE_NOT_CONFIGURED"

    with pytest.raises(AppError) as no_key:
        await transcribe_audio_bytes(validated, settings=Settings(groq_api_key=None))
    assert no_key.value.http_status == 503 and no_key.value.code == "VOICE_NOT_CONFIGURED"

    cfg = Settings(groq_api_key=SecretStr("test-key-not-real"))

    # Happy path + >2000 char cap
    mock_client = SimpleNamespace(
        audio=SimpleNamespace(
            transcriptions=SimpleNamespace(
                create=AsyncMock(
                    return_value=SimpleNamespace(text="a" * 2500, language="hindi")
                )
            )
        ),
        close=AsyncMock(),
    )
    with patch("openai.AsyncOpenAI", return_value=mock_client):
        res = await transcribe_audio_bytes(validated, settings=cfg, language="auto")
    assert len(res.text) == MAX_TRANSCRIPT_CHARS and res.language == "hindi"
    mock_client.close.assert_awaited_once()

    # Empty silence -> 422
    mock_client.audio.transcriptions.create = AsyncMock(
        return_value=SimpleNamespace(text="   ", language="english")
    )
    with patch("openai.AsyncOpenAI", return_value=mock_client), pytest.raises(AppError) as empty:
        await transcribe_audio_bytes(validated, settings=cfg)
    assert empty.value.http_status == 422 and empty.value.code == "EMPTY_TRANSCRIPT"

    # Timeout -> 504
    mock_client.audio.transcriptions.create = AsyncMock(side_effect=TimeoutError("slow"))
    with patch("openai.AsyncOpenAI", return_value=mock_client), pytest.raises(AppError) as timed:
        await transcribe_audio_bytes(validated, settings=cfg)
    assert timed.value.http_status == 504 and timed.value.code == "STT_TIMEOUT"

    # Unknown upstream error -> safe 502 (no secret leak)
    mock_client.audio.transcriptions.create = AsyncMock(
        side_effect=RuntimeError("gsk_secret_internal")
    )
    with patch("openai.AsyncOpenAI", return_value=mock_client), pytest.raises(AppError) as boom:
        await transcribe_audio_bytes(validated, settings=cfg)
    assert boom.value.http_status == 502 and boom.value.code == "STT_PROVIDER_ERROR"
    assert "gsk_secret_internal" not in boom.value.message
