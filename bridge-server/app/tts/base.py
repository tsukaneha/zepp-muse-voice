"""Abstract interface for pluggable TTS reply synthesis adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TTSResult:
    audio_bytes: bytes
    audio_format: str = "mp3"


class TTSAdapter(ABC):
    """Base contract for CPU-friendly TTS backends."""

    @abstractmethod
    async def synthesize(self, text: str, language: str | None = None) -> TTSResult:
        """Synthesize text into low-bitrate audio bytes (MP3)."""

    @abstractmethod
    def status(self) -> dict[str, Any]:
        """Return health metadata for GET /health."""
