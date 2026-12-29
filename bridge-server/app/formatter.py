"""Plain-text formatter for small Amazfit Balance (480x480) displays."""

from __future__ import annotations

import re
from dataclasses import dataclass

_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n?(.*?)```", re.DOTALL)
_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:[^)]+)\)")
_HEADING_RE = re.compile(r"(?m)^\s{0,3}#{1,6}\s+")
_BLOCKQUOTE_RE = re.compile(r"(?m)^\s*>\s?")
_LIST_MARKER_RE = re.compile(r"(?m)^\s*[-*+]\s+")
_BOLD_ITALIC_RE = re.compile(r"(\*\*\*|___|\*\*|__|\*|_)([^\n]+?)\1")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


@dataclass(frozen=True)
class FormattedReply:
    display_text: str
    chunks: list[str]
    truncated: bool


def strip_markdown(text: str) -> str:
    """Convert Markdown text into readable plain text for watch display."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _FENCE_RE.sub(lambda m: m.group(1).strip(), cleaned)
    cleaned = _LINK_RE.sub(r"\1", cleaned)
    cleaned = _HEADING_RE.sub("", cleaned)
    cleaned = _BLOCKQUOTE_RE.sub("", cleaned)
    cleaned = _LIST_MARKER_RE.sub("・", cleaned)
    # Run bold/italic stripping twice to unwind nested emphasis
    for _ in range(2):
        cleaned = _BOLD_ITALIC_RE.sub(r"\2", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = "\n".join(_MULTI_SPACE_RE.sub(" ", line).strip() for line in cleaned.split("\n"))
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned).strip()
    return cleaned


def split_chunks(text: str, chunk_size: int) -> list[str]:
    """Split text into watch-friendly chunks preferring line/sentence boundaries."""
    if not text:
        return []
    size = max(20, chunk_size)
    chunks: list[str] = []
    remaining = text
    while len(remaining) > size:
        window = remaining[:size]
        cut = max(
            window.rfind("\n"),
            window.rfind("。"),
            window.rfind("！"),
            window.rfind("？"),
            window.rfind(". "),
            window.rfind(" "),
        )
        if cut < size // 3:
            cut = size
        else:
            cut += 1
        part = remaining[:cut].strip()
        if part:
            chunks.append(part)
        remaining = remaining[cut:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


def format_for_watch(text: str, max_chars: int = 600, chunk_size: int = 180) -> FormattedReply:
    """Format Muse reply text for Zepp OS watch display."""
    plain = strip_markdown(text)
    limit = max(20, max_chars)
    truncated = False
    if len(plain) > limit:
        truncated = True
        ellipsis = "…"
        plain = plain[: limit - len(ellipsis)].rstrip() + ellipsis
    return FormattedReply(
        display_text=plain,
        chunks=split_chunks(plain, chunk_size),
        truncated=truncated,
    )
