"""VRAM-safe STT manager: lazy/eager preload, asyncio.Lock serialization, and idle auto-unload."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from pathlib import Path
from typing import Any

from ..errors import BridgeError
from .base import STTAdapter, STTResult

logger = logging.getLogger(__name__)


class STTManager:
    """Coordinates exclusive access, optional startup preload, and idle VRAM release."""

    def __init__(
        self,
        adapter: STTAdapter,
        idle_unload_seconds: float = 300.0,
        timeout_seconds: float = 45.0,
        preload_on_startup: bool = False,
    ) -> None:
        self.adapter = adapter
        self.idle_unload_seconds = idle_unload_seconds
        self.timeout_seconds = timeout_seconds
        self.preload_on_startup = preload_on_startup
        self._lock = asyncio.Lock()
        self._last_used: float | None = None
        self._monitor_task: asyncio.Task[None] | None = None
        self._preload_task: asyncio.Task[None] | None = None
        self._stopping = False

    async def _preload_background(self) -> None:
        t0 = time.monotonic()
        try:
            async with self._lock:
                if self._stopping or self.adapter.is_loaded():
                    return
                await asyncio.to_thread(self.adapter.preload_sync)
                self._last_used = time.monotonic()
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            logger.info("STT startup preload completed in %d ms", elapsed_ms)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("STT startup preload failed (will retry on first request): %s", exc)

    async def start(self) -> None:
        """Start background idle-unload monitor and optional startup preload."""
        self._stopping = False
        if self.idle_unload_seconds > 0 and self._monitor_task is None:
            self._monitor_task = asyncio.create_task(self._idle_monitor_loop())
        if self.preload_on_startup and self._preload_task is None:
            self._preload_task = asyncio.create_task(self._preload_background())

    async def stop(self) -> None:
        """Stop background tasks and release resident model weights."""
        self._stopping = True
        if self._preload_task is not None:
            self._preload_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._preload_task
            self._preload_task = None
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._monitor_task
            self._monitor_task = None
        await self.unload()

    async def _idle_monitor_loop(self) -> None:
        interval = min(5.0, max(0.05, self.idle_unload_seconds / 4.0))
        while not self._stopping:
            await asyncio.sleep(interval)
            if self._stopping or not self.adapter.is_loaded() or self._last_used is None:
                continue
            if (time.monotonic() - self._last_used) >= self.idle_unload_seconds:
                async with self._lock:
                    if self.adapter.is_loaded() and self._last_used is not None:
                        if (time.monotonic() - self._last_used) >= self.idle_unload_seconds:
                            await asyncio.to_thread(self.adapter.unload_sync)

    async def transcribe(self, wav_path: Path, language: str | None = None) -> STTResult:
        """Run serialized STT transcription with timeout protection."""
        async with self._lock:
            self._last_used = time.monotonic()
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(self.adapter.transcribe_sync, wav_path, language),
                    timeout=self.timeout_seconds,
                )
            except asyncio.TimeoutError as exc:
                raise BridgeError(
                    504,
                    "STT_TIMEOUT",
                    f"STT transcription timed out after {self.timeout_seconds:.1f}s.",
                ) from exc
            finally:
                self._last_used = time.monotonic()
            return result

    async def unload(self) -> None:
        """Explicitly unload model weights under lock."""
        async with self._lock:
            if self.adapter.is_loaded():
                await asyncio.to_thread(self.adapter.unload_sync)

    def status(self) -> dict[str, Any]:
        info = dict(self.adapter.status())
        info["loaded"] = self.adapter.is_loaded()
        info["idle_unload_seconds"] = self.idle_unload_seconds
        return info
