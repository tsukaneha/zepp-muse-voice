"""Mock STT adapter for offline automated tests."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from .base import STTAdapter, STTResult


class MockSTTAdapter(STTAdapter):
    """Deterministic STT stub tracking load, unload, and concurrency."""

    def __init__(
        self,
        fixed_text: str = "明日の天気を教えて",
        language: str = "ja",
        delay_seconds: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        self.fixed_text = fixed_text
        self.language = language
        self.delay_seconds = delay_seconds
        self.error = error
        self._loaded = False
        self._state_lock = threading.Lock()
        self.load_count = 0
        self.unload_count = 0
        self.call_count = 0
        self.in_flight = 0
        self.max_in_flight = 0

    def is_loaded(self) -> bool:
        return self._loaded

    def preload_sync(self) -> None:
        with self._state_lock:
            if not self._loaded:
                self._loaded = True
                self.load_count += 1

    def transcribe_sync(self, wav_path: Path, language: str | None = None) -> STTResult:
        with self._state_lock:
            if not self._loaded:
                self._loaded = True
                self.load_count += 1
            self.call_count += 1
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.delay_seconds > 0:
                time.sleep(self.delay_seconds)
            if self.error is not None:
                raise self.error
            return STTResult(text=self.fixed_text, language=language or self.language, duration_seconds=1.0)
        finally:
            with self._state_lock:
                self.in_flight -= 1

    def unload_sync(self) -> None:
        with self._state_lock:
            if self._loaded:
                self._loaded = False
                self.unload_count += 1

    def status(self) -> dict[str, Any]:
        return {
            "backend": "mock",
            "model_size": "mock",
            "compute_type": "mock",
            "configured_device": "cpu",
            "active_device": "cpu" if self._loaded else None,
            "cuda_available": False,
        }
