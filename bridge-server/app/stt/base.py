"""Abstract interface for Speech-to-Text adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class STTResult:
    text: str
    language: str = "ja"
    duration_seconds: float | None = None


class STTAdapter(ABC):
    """Base contract for pluggable STT backends (faster-whisper / mock)."""

    @abstractmethod
    def is_loaded(self) -> bool:
        """Return True if model weights are currently resident in memory/VRAM."""

    def preload_sync(self) -> None:
        """Optionally warm up/load model weights before the first request."""
        return None

    @abstractmethod
    def transcribe_sync(self, wav_path: Path, language: str | None = None) -> STTResult:
        """Synchronously transcribe a 16kHz mono WAV file (called under STTManager lock)."""

    @abstractmethod
    def unload_sync(self) -> None:
        """Release model weights and reclaim memory/VRAM."""

    @abstractmethod
    def status(self) -> dict[str, Any]:
        """Return health metadata for GET /health."""
