"""Mock Muse adapter for offline automated tests."""

from __future__ import annotations

import asyncio
from typing import Any

from .base import MuseAdapter, MuseResult, MuseStatusUpdate, StatusCallback


class MockMuseAdapter(MuseAdapter):
    """Deterministic Muse stub supporting reply templates, status streams, and error injection."""

    def __init__(
        self,
        reply_prefix: str = "**Muse応答**: ",
        delay_seconds: float = 0.0,
        error: Exception | None = None,
        status_sequence: list[MuseStatusUpdate] | None = None,
        status_interval_seconds: float = 0.0,
        muse_name: str | None = "Muse",
    ) -> None:
        self.reply_prefix = reply_prefix
        self.delay_seconds = delay_seconds
        self.error = error
        self.status_sequence = list(status_sequence) if status_sequence else []
        self.status_interval_seconds = status_interval_seconds
        self.muse_name = muse_name
        self.calls: list[tuple[str, str | None]] = []

    async def send_message(
        self,
        text: str,
        session_id: str | None = None,
        on_status: StatusCallback | None = None,
    ) -> MuseResult:
        self.calls.append((text, session_id))
        if on_status is not None and self.status_sequence:
            for update in self.status_sequence:
                on_status(update)
                if self.status_interval_seconds > 0:
                    await asyncio.sleep(self.status_interval_seconds)
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.error is not None:
            raise self.error
        return MuseResult(reply_text=f"{self.reply_prefix}{text}", session_id=session_id)

    async def get_muse_name(self) -> str | None:
        return self.muse_name

    def status(self) -> dict[str, Any]:
        return {
            "backend": "mock",
            "ready": True,
            "socket_present": False,
        }
