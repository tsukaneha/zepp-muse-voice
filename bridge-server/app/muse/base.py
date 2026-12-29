"""Abstract interface for Muse backend adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable

ACTIVITY_LABELS_JA: dict[str, str] = {
    "thinking": "考え中",
    "researching": "調査中",
    "planning": "計画中",
    "working": "作業中",
    "processing": "処理中",
    "executing": "実行中",
    "generating": "生成中",
    "responding": "応答作成中",
    "speaking": "応答中",
    "listening": "待機中",
}

ACTIVITY_LABELS_EN: dict[str, str] = {
    "thinking": "Thinking",
    "researching": "Researching",
    "planning": "Planning",
    "working": "Working",
    "processing": "Processing",
    "executing": "Executing",
    "generating": "Generating",
    "responding": "Responding",
    "speaking": "Speaking",
    "listening": "Listening",
}


def normalize_language(language: str | None) -> str:
    """Normalize a BCP-47/short language tag to 'en' or 'ja' (default 'ja')."""
    raw = (language or "").strip().lower()
    if raw.startswith("en"):
        return "en"
    return "ja"


def format_activity_label(activity_code: str | None, language: str = "ja") -> str:
    """Convert Muse activity_code into a concise Japanese or English watch label."""
    code = (activity_code or "").strip().lower()
    if not code or code in ("idle", "online"):
        return ""
    lang = normalize_language(language)
    if lang == "en":
        return ACTIVITY_LABELS_EN.get(code, "Working")
    return ACTIVITY_LABELS_JA.get(code, "動作中")


@dataclass(frozen=True)
class MuseStatusUpdate:
    activity_code: str | None
    activity_text: str | None
    status_label: str
    partial_reply: str | None = None


@dataclass(frozen=True)
class MuseResult:
    reply_text: str
    session_id: str | None = None


StatusCallback = Callable[[MuseStatusUpdate], None]


class MuseAdapter(ABC):
    """Base contract for pluggable Muse backends (musegadget / mock)."""

    @abstractmethod
    async def send_message(
        self,
        text: str,
        session_id: str | None = None,
        on_status: StatusCallback | None = None,
    ) -> MuseResult:
        """Send a user prompt and return Muse's reply text."""

    async def get_muse_name(self) -> str | None:
        """Return Muse's display name if supported by the backend."""
        return None

    @abstractmethod
    def status(self) -> dict[str, Any]:
        """Return health metadata for GET /health."""
