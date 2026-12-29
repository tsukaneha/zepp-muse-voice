"""TTS synthesis orchestrator with trimming, timeout, size cap, and graceful degrade."""

from __future__ import annotations

import asyncio
import base64
import time
from dataclasses import dataclass
from typing import Any

from ..errors import BridgeError
from .base import TTSAdapter


def trim_for_tts(text: str, max_chars: int) -> str:
    """Trim watch display text at sentence boundaries for compact spoken replies."""
    cleaned = text.strip()
    if not cleaned:
        return ""
    limit = max(20, max_chars)
    if len(cleaned) <= limit:
        return cleaned
    window = cleaned[:limit]
    cut = max(
        window.rfind("。"),
        window.rfind("！"),
        window.rfind("？"),
        window.rfind("\n"),
        window.rfind(". "),
        window.rfind("! "),
        window.rfind("? "),
    )
    if cut >= limit // 3:
        return cleaned[: cut + 1].strip()
    return window.rstrip()


@dataclass(frozen=True)
class TTSOutcome:
    status: str  # "ok" | "disabled" | "skipped" | "error"
    audio_base64: str | None = None
    audio_format: str | None = None
    audio_bytes: int = 0
    error_message: str | None = None
    elapsed_ms: int = 0


class TTSService:
    """Wraps a TTSAdapter so synthesis failures never break text responses."""

    def __init__(
        self,
        adapter: TTSAdapter,
        enabled: bool = False,
        max_chars: int = 200,
        max_audio_bytes: int = 256 * 1024,
        timeout_seconds: float = 15.0,
    ) -> None:
        self.adapter = adapter
        self.enabled = enabled
        self.max_chars = max_chars
        self.max_audio_bytes = max_audio_bytes
        self.timeout_seconds = timeout_seconds

    def status(self) -> dict[str, Any]:
        info = dict(self.adapter.status())
        info["enabled"] = self.enabled
        info["max_chars"] = self.max_chars
        return info

    async def synthesize_reply(
        self,
        text: str,
        requested: bool | None = None,
        language: str | None = None,
    ) -> TTSOutcome:
        should_run = self.enabled if requested is None else (self.enabled and requested)
        if not should_run:
            return TTSOutcome(status="disabled")

        backend = str(self.adapter.status().get("backend") or "disabled")
        if backend == "disabled":
            return TTSOutcome(status="disabled")

        spoken = trim_for_tts(text, self.max_chars)
        if not spoken:
            return TTSOutcome(status="skipped")

        t0 = time.monotonic()
        try:
            res = await asyncio.wait_for(
                self.adapter.synthesize(spoken, language=language),
                timeout=self.timeout_seconds,
            )
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            if not res.audio_bytes:
                return TTSOutcome(status="error", error_message="TTS returned empty audio.", elapsed_ms=elapsed_ms)
            if len(res.audio_bytes) > self.max_audio_bytes:
                return TTSOutcome(
                    status="error",
                    error_message=(
                        f"TTS audio ({len(res.audio_bytes)} bytes) exceeds limit ({self.max_audio_bytes} bytes)."
                    ),
                    elapsed_ms=elapsed_ms,
                )
            return TTSOutcome(
                status="ok",
                audio_base64=base64.b64encode(res.audio_bytes).decode("ascii"),
                audio_format=res.audio_format,
                audio_bytes=len(res.audio_bytes),
                elapsed_ms=elapsed_ms,
            )
        except asyncio.TimeoutError:
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            return TTSOutcome(
                status="error",
                error_message=f"TTS timed out after {self.timeout_seconds:.1f}s.",
                elapsed_ms=elapsed_ms,
            )
        except BridgeError as exc:
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            return TTSOutcome(status="error", error_message=exc.message, elapsed_ms=elapsed_ms)
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            return TTSOutcome(status="error", error_message=f"TTS error: {exc}", elapsed_ms=elapsed_ms)
