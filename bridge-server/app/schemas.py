"""Pydantic schemas matching docs/design.md HTTP API contract."""

from __future__ import annotations

from pydantic import BaseModel, Field


class TimingsMs(BaseModel):
    decode: int = 0
    stt: int = 0
    muse: int = 0
    tts: int = 0
    total: int = 0


class TTSHealth(BaseModel):
    enabled: bool = False
    backend: str = "disabled"
    ready: bool = False
    voice: str | None = None
    max_chars: int = 200


class STTHealth(BaseModel):
    backend: str
    model_size: str
    compute_type: str
    configured_device: str
    active_device: str | None = None
    cuda_available: bool = False
    loaded: bool = False
    idle_unload_seconds: float = 300.0


class MuseHealth(BaseModel):
    backend: str
    ready: bool = False
    socket_present: bool = False


class HealthResponse(BaseModel):
    status: str = "ok"
    ffmpeg_available: bool
    stt: STTHealth
    muse: MuseHealth
    tts: TTSHealth = Field(default_factory=TTSHealth)


class VoiceCommandJsonRequest(BaseModel):
    audio_base64: str = Field(..., min_length=1)
    format: str = Field(default="opus", min_length=1, max_length=16)
    filename: str | None = Field(default="voice_cmd.opus", max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    language: str | None = Field(default=None, max_length=16)
    tts: bool | None = None


class TextCommandRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, max_length=128)
    language: str | None = Field(default=None, max_length=16)
    tts: bool | None = None


class CommandResponse(BaseModel):
    request_id: str
    status: str
    transcript: str = ""
    muse_reply: str = ""
    display_text: str = ""
    chunks: list[str] = Field(default_factory=list)
    truncated: bool = False
    tts_status: str = "disabled"
    reply_audio_base64: str | None = None
    reply_audio_format: str | None = None
    reply_audio_bytes: int = 0
    tts_error: str | None = None
    timings_ms: TimingsMs = Field(default_factory=TimingsMs)
    error_code: str | None = None
    error_message: str | None = None


class JobStatusResponse(BaseModel):
    job_id: str | None = None
    request_id: str
    status: str
    stage: str = "muse"
    muse_name: str | None = None
    transcript: str = ""
    muse_status_code: str | None = None
    muse_status_label: str = ""
    muse_status_text: str | None = None
    partial_reply: str = ""
    elapsed_ms: int = 0
    muse_reply: str = ""
    display_text: str = ""
    chunks: list[str] = Field(default_factory=list)
    truncated: bool = False
    tts_status: str = "disabled"
    reply_audio_base64: str | None = None
    reply_audio_format: str | None = None
    reply_audio_bytes: int = 0
    tts_error: str | None = None
    timings_ms: TimingsMs = Field(default_factory=TimingsMs)
    error_code: str | None = None
    error_message: str | None = None
