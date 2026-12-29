"""Tests for watch plain-text reply formatter."""

from __future__ import annotations

from app.formatter import format_for_watch, strip_markdown


def test_strip_markdown_basic() -> None:
    raw = "# タイトル\n\n**重要** な `code` と [リンク](https://example.com)。\n- 項目1\n- 項目2\n> 引用"
    plain = strip_markdown(raw)
    assert "#" not in plain
    assert "**" not in plain
    assert "`" not in plain
    assert "https://example.com" not in plain
    assert "タイトル" in plain
    assert "重要" in plain
    assert "code" in plain
    assert "リンク" in plain
    assert "・項目1" in plain


def test_format_truncates_and_chunks() -> None:
    long_text = "これはテスト文章です。" * 40
    formatted = format_for_watch(long_text, max_chars=120, chunk_size=45)
    assert formatted.truncated is True
    assert len(formatted.display_text) <= 120
    assert formatted.display_text.endswith("…")
    assert len(formatted.chunks) >= 2
    assert all(len(c) <= 45 for c in formatted.chunks)
