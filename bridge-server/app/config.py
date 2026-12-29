"""Environment-driven configuration for bridge-server."""

from __future__ import annotations

import os
from dataclasses import dataclass

UNSAFE_TURING_COMPUTE_TYPES = {"float16"}


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _parse_float(raw: str | None, default: float) -> float:
    if raw is None or raw.strip() == "":
        return default
    return float(raw.strip())


def _parse_int(raw: str | None, default: int) -> int:
    if raw is None or raw.strip() == "":
        return default
    return int(raw.strip())


@dataclass(frozen=True)
class Settings:
    """Server settings with VRAM-safe, broadly compatible defaults."""

    # Server & auth
    host: str = "0.0.0.0"
    port: int = 8000
    auth_token: str = ""
    allow_unauthenticated: bool = False

    # Audio decode
    ffmpeg_bin: str = "ffmpeg"
    max_upload_bytes: int = 10 * 1024 * 1024
    decode_timeout_seconds: float = 15.0

    # STT (avoid float16 corruption on incompatible GPUs; guard VRAM usage)
    stt_backend: str = "faster_whisper"
    stt_model_size: str = "large-v3-turbo"
    stt_language: str = "ja"
    stt_compute_type: str = "int8_float32"
    stt_allow_unsafe_float16: bool = False
    stt_device: str = "auto"
    stt_fallback_to_cpu: bool = False
    stt_vad_filter: bool = True
    stt_vad_min_silence_ms: int = 500
    stt_idle_unload_seconds: float = 300.0
    stt_timeout_seconds: float = 45.0
    stt_beam_size: int = 1
    stt_without_timestamps: bool = True
    stt_condition_on_previous_text: bool = False
    stt_preload_on_startup: bool = False

    # Muse adapter
    muse_backend: str = "musegadget"
    musegadget_bin: str = "musegadget"
    musegadget_socket: str = "/run/musegadget/musegadget.sock"
    musegadget_state_dir: str = "/var/lib/musegadget"
    muse_timeout_seconds: float = 300.0
    job_ttl_seconds: float = 600.0

    # Watch reply formatting
    max_display_chars: int = 600
    chunk_size_chars: int = 180

    # Optional TTS reply synthesis (CPU-friendly to preserve GPU VRAM for STT)
    tts_enabled: bool = False
    tts_backend: str = "disabled"
    tts_max_chars: int = 200
    tts_mp3_bitrate: str = "16k"
    tts_max_audio_bytes: int = 256 * 1024
    tts_timeout_seconds: float = 30.0
    tts_voicevox_url: str = "http://127.0.0.1:50021"
    tts_voicevox_speaker: int = 1
    tts_piper_bin: str = "piper"
    tts_piper_model: str = ""
    tts_edge_voice: str = "ja-JP-NanamiNeural"
    tts_edge_voice_en: str = "en-US-AriaNeural"

    def __post_init__(self) -> None:
        compute = self.stt_compute_type.strip().lower()
        if self.stt_backend == "faster_whisper" and compute in UNSAFE_TURING_COMPUTE_TYPES:
            if not self.stt_allow_unsafe_float16:
                raise ValueError(
                    "STT_COMPUTE_TYPE=float16 is disabled by default because some GPUs "
                    "(e.g. non-Tensor-Core Turing / GTX 16 series) produce corrupted output. "
                    "Use 'int8_float32' or 'int8', or set STT_ALLOW_UNSAFE_FLOAT16=true to override explicitly."
                )
        if self.stt_backend not in ("faster_whisper", "mock"):
            raise ValueError(f"Unsupported STT_BACKEND: {self.stt_backend!r}")
        if self.muse_backend not in ("musegadget", "mock"):
            raise ValueError(f"Unsupported MUSE_BACKEND: {self.muse_backend!r}")
        if self.tts_backend not in ("disabled", "mock", "voicevox", "piper", "edge_tts"):
            raise ValueError(f"Unsupported TTS_BACKEND: {self.tts_backend!r}")
        if self.stt_device not in ("auto", "cuda", "cpu"):
            raise ValueError(f"Unsupported STT_DEVICE: {self.stt_device!r}")
        if self.stt_idle_unload_seconds < 0:
            raise ValueError("STT_IDLE_UNLOAD_SECONDS must be >= 0")
        if self.stt_beam_size < 1:
            raise ValueError("STT_BEAM_SIZE must be >= 1")

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            host=os.getenv("BRIDGE_HOST", "0.0.0.0").strip(),
            port=_parse_int(os.getenv("BRIDGE_PORT"), 8000),
            auth_token=os.getenv("BRIDGE_AUTH_TOKEN", "").strip(),
            allow_unauthenticated=_parse_bool(os.getenv("ALLOW_UNAUTHENTICATED"), False),
            ffmpeg_bin=os.getenv("FFMPEG_BIN", "ffmpeg").strip(),
            max_upload_bytes=_parse_int(os.getenv("MAX_UPLOAD_BYTES"), 10 * 1024 * 1024),
            decode_timeout_seconds=_parse_float(os.getenv("DECODE_TIMEOUT_SECONDS"), 15.0),
            stt_backend=os.getenv("STT_BACKEND", "faster_whisper").strip().lower(),
            stt_model_size=os.getenv("STT_MODEL_SIZE", "large-v3-turbo").strip(),
            stt_language=os.getenv("STT_LANGUAGE", "ja").strip(),
            stt_compute_type=os.getenv("STT_COMPUTE_TYPE", "int8_float32").strip().lower(),
            stt_allow_unsafe_float16=_parse_bool(os.getenv("STT_ALLOW_UNSAFE_FLOAT16"), False),
            stt_device=os.getenv("STT_DEVICE", "auto").strip().lower(),
            stt_fallback_to_cpu=_parse_bool(os.getenv("STT_FALLBACK_TO_CPU"), False),
            stt_vad_filter=_parse_bool(os.getenv("STT_VAD_FILTER"), True),
            stt_vad_min_silence_ms=_parse_int(os.getenv("STT_VAD_MIN_SILENCE_MS"), 500),
            stt_idle_unload_seconds=_parse_float(os.getenv("STT_IDLE_UNLOAD_SECONDS"), 300.0),
            stt_timeout_seconds=_parse_float(os.getenv("STT_TIMEOUT_SECONDS"), 45.0),
            stt_beam_size=_parse_int(os.getenv("STT_BEAM_SIZE"), 1),
            stt_without_timestamps=_parse_bool(os.getenv("STT_WITHOUT_TIMESTAMPS"), True),
            stt_condition_on_previous_text=_parse_bool(os.getenv("STT_CONDITION_ON_PREVIOUS_TEXT"), False),
            stt_preload_on_startup=_parse_bool(os.getenv("STT_PRELOAD_ON_STARTUP"), False),
            muse_backend=os.getenv("MUSE_BACKEND", "musegadget").strip().lower(),
            musegadget_bin=os.getenv("MUSEGADGET_BIN", "musegadget").strip(),
            musegadget_socket=os.getenv("MUSEGADGET_SOCKET", "/run/musegadget/musegadget.sock").strip(),
            musegadget_state_dir=os.getenv("MUSEGADGET_STATE_DIR", "/var/lib/musegadget").strip(),
            muse_timeout_seconds=_parse_float(os.getenv("MUSE_TIMEOUT_SECONDS"), 300.0),
            job_ttl_seconds=_parse_float(os.getenv("JOB_TTL_SECONDS"), 600.0),
            max_display_chars=_parse_int(os.getenv("MAX_DISPLAY_CHARS"), 600),
            chunk_size_chars=_parse_int(os.getenv("CHUNK_SIZE_CHARS"), 180),
            tts_enabled=_parse_bool(os.getenv("TTS_ENABLED"), False),
            tts_backend=os.getenv("TTS_BACKEND", "disabled").strip().lower(),
            tts_max_chars=_parse_int(os.getenv("TTS_MAX_CHARS"), 200),
            tts_mp3_bitrate=os.getenv("TTS_MP3_BITRATE", "16k").strip(),
            tts_max_audio_bytes=_parse_int(os.getenv("TTS_MAX_AUDIO_BYTES"), 256 * 1024),
            tts_timeout_seconds=_parse_float(os.getenv("TTS_TIMEOUT_SECONDS"), 30.0),
            tts_voicevox_url=os.getenv("TTS_VOICEVOX_URL", "http://127.0.0.1:50021").strip().rstrip("/"),
            tts_voicevox_speaker=_parse_int(os.getenv("TTS_VOICEVOX_SPEAKER"), 1),
            tts_piper_bin=os.getenv("TTS_PIPER_BIN", "piper").strip(),
            tts_piper_model=os.getenv("TTS_PIPER_MODEL", "").strip(),
            tts_edge_voice=os.getenv("TTS_EDGE_VOICE", "ja-JP-NanamiNeural").strip(),
            tts_edge_voice_en=os.getenv("TTS_EDGE_VOICE_EN", "en-US-AriaNeural").strip(),
        )
