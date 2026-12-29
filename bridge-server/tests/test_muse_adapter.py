"""Tests for MuseAdapter implementations (Mock and MuseGadget CLI stub)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from app.errors import BridgeError
from app.muse.base import MuseStatusUpdate, format_activity_label
from app.muse.mock_adapter import MockMuseAdapter
from app.muse.musegadget_adapter import (
    MuseGadgetAdapter,
    _consume_subscribe_stream,
    parse_chat_event,
)


@pytest.mark.asyncio
async def test_mock_muse_adapter() -> None:
    seq = [
        MuseStatusUpdate(activity_code="thinking", activity_text="確認中", status_label="考え中"),
        MuseStatusUpdate(activity_code="responding", activity_text=None, status_label="応答作成中", partial_reply="こ"),
    ]
    muse = MockMuseAdapter(reply_prefix="OK:", status_sequence=seq, muse_name="MyMuse")
    seen: list[MuseStatusUpdate] = []
    res = await muse.send_message("テスト", session_id="s1", on_status=seen.append)
    assert res.reply_text == "OK:テスト"
    assert res.session_id == "s1"
    assert muse.calls == [("テスト", "s1")]
    assert muse.status()["ready"] is True
    assert await muse.get_muse_name() == "MyMuse"
    assert seen == seq


def test_parse_chat_event_and_labels() -> None:
    assert format_activity_label("researching") == "調査中"
    assert format_activity_label("researching", "en") == "Researching"
    assert format_activity_label("thinking", "en-US") == "Thinking"
    assert format_activity_label("unknown_code", "en") == "Working"
    assert format_activity_label("idle") == ""
    assert format_activity_label("idle", "en") == ""
    assert format_activity_label("unknown_code") == "動作中"

    buf: list[str] = []
    u1 = parse_chat_event(
        {
            "type": "event",
            "event": "agent.status",
            "payload": {"activity_code": "researching", "activity_text": "天気を\x07調査中"},
        },
        buf,
    )
    assert u1 == MuseStatusUpdate(activity_code="researching", activity_text="天気を調査中", status_label="調査中")

    assert (
        parse_chat_event(
            {"type": "event", "event": "agent.status", "payload": {"activity_code": "idle"}},
            buf,
        )
        is None
    )

    u2 = parse_chat_event(
        {
            "type": "event",
            "event": "task.status",
            "payload": {"status": "running", "activity_text": "実行中"},
        },
        buf,
    )
    assert u2 == MuseStatusUpdate(activity_code="working", activity_text="実行中", status_label="作業中")

    u3 = parse_chat_event(
        {"type": "event", "event": "delta.text_append", "payload": {"text": "晴れ"}},
        buf,
    )
    assert u3 is not None and u3.partial_reply == "晴れ" and u3.status_label == "応答作成中"

    u4 = parse_chat_event(
        {"type": "event", "event": "delta.text_append", "payload": {"text": "です"}},
        buf,
    )
    assert u4 is not None and u4.partial_reply == "晴れです"

    u5 = parse_chat_event(
        {
            "type": "event",
            "event": "message.assistant",
            "payload": {"role": "assistant", "display_text": "明日は晴れです！"},
        },
        buf,
    )
    assert u5 is not None and u5.partial_reply == "明日は晴れです！"


@pytest.mark.asyncio
async def test_consume_subscribe_stream() -> None:
    import asyncio
    import json

    reader = asyncio.StreamReader()
    lines = [
        {"type": "ready"},
        {
            "type": "chat_event",
            "event": {
                "type": "event",
                "event": "agent.status",
                "payload": {"activity_code": "thinking", "activity_text": "整理中", "session_id": "s1"},
            },
        },
        {
            "type": "chat_event",
            "event": {
                "type": "event",
                "event": "agent.status",
                "payload": {"activity_code": "executing", "activity_text": "別チャット", "session_id": "other"},
            },
        },
        {
            "type": "chat_event",
            "event": {
                "type": "event",
                "event": "delta.text_append",
                "payload": {"text": "了解です", "session_id": "s1"},
            },
        },
    ]
    for item in lines:
        reader.feed_data((json.dumps(item, ensure_ascii=False) + "\n").encode("utf-8"))
    reader.feed_eof()

    ready = asyncio.Event()
    updates: list[MuseStatusUpdate] = []
    await _consume_subscribe_stream(reader, ready, updates.append, session_id="s1")

    assert ready.is_set()
    assert len(updates) == 2
    assert updates[0].status_label == "考え中"
    assert updates[0].activity_text == "整理中"
    assert updates[1].partial_reply == "了解です"


@pytest.mark.asyncio
async def test_musegadget_plain_and_json_stdout(tmp_path: Path) -> None:
    plain_stub = tmp_path / "stub_plain.py"
    plain_stub.write_text("import sys; print('プレーン応答')", encoding="utf-8")
    adapter_plain = MuseGadgetAdapter(
        cmd_prefix=[sys.executable, str(plain_stub)],
        socket_path=str(tmp_path / "missing.sock"),
        timeout_seconds=5.0,
    )
    res1 = await adapter_plain.send_message("質問")
    assert res1.reply_text == "プレーン応答"

    json_stub = tmp_path / "stub_json.py"
    json_stub.write_text('import json; print(json.dumps({"reply": "JSON応答"}))', encoding="utf-8")
    adapter_json = MuseGadgetAdapter(
        cmd_prefix=[sys.executable, str(json_stub)],
        socket_path=str(tmp_path / "missing.sock"),
        timeout_seconds=5.0,
    )
    res2 = await adapter_json.send_message("質問", session_id="abc")
    assert res2.reply_text == "JSON応答"


@pytest.mark.asyncio
async def test_musegadget_errors_and_missing_binary(tmp_path: Path) -> None:
    missing = MuseGadgetAdapter(binary="definitely-not-installed-musegadget-xyz")
    with pytest.raises(BridgeError) as exc1:
        await missing.send_message("hi")
    assert exc1.value.http_status == 503
    assert exc1.value.error_code == "MUSE_UNAVAILABLE"

    fail_stub = tmp_path / "stub_fail.py"
    fail_stub.write_text("import sys; sys.stderr.write('boom'); sys.exit(2)", encoding="utf-8")
    failing = MuseGadgetAdapter(cmd_prefix=[sys.executable, str(fail_stub)], timeout_seconds=5.0)
    with pytest.raises(BridgeError) as exc2:
        await failing.send_message("hi")
    assert exc2.value.http_status == 502
    assert exc2.value.error_code == "MUSE_ERROR"

    slow_stub = tmp_path / "stub_slow.py"
    slow_stub.write_text("import time; time.sleep(5)", encoding="utf-8")
    slow = MuseGadgetAdapter(cmd_prefix=[sys.executable, str(slow_stub)], timeout_seconds=0.1)
    with pytest.raises(BridgeError) as exc3:
        await slow.send_message("hi")
    assert exc3.value.http_status == 504
    assert exc3.value.error_code == "MUSE_TIMEOUT"


@pytest.mark.asyncio
async def test_musegadget_unix_socket_protocol(tmp_path: Path) -> None:
    import json
    import socket
    import threading

    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("AF_UNIX not available on this platform")

    sock_path = tmp_path / "musegadget.sock"
    responses = [
        {"ok": True, "reply": "こんにちは、MyMuseです！"},
        {"ok": False, "error": "not paired"},
        {"ok": True, "reply": None, "detail": "still thinking"},
    ]
    idx = {"n": 0}
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    server.listen(4)

    def serve() -> None:
        while idx["n"] < len(responses):
            conn, _ = server.accept()
            with conn:
                _ = conn.makefile("rb").readline()
                payload = json.dumps(responses[idx["n"]], ensure_ascii=False).encode("utf-8") + b"\n"
                idx["n"] += 1
                conn.sendall(payload)

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    try:
        adapter = MuseGadgetAdapter(socket_path=str(sock_path), timeout_seconds=5.0)
        assert adapter.status()["socket_present"] is True
        assert adapter.status()["ready"] is True

        res = await adapter.send_message("やあ")
        assert res.reply_text == "こんにちは、MyMuseです！"

        with pytest.raises(BridgeError) as exc_err:
            await adapter.send_message("err")
        assert exc_err.value.error_code == "MUSE_ERROR"

        with pytest.raises(BridgeError) as exc_to:
            await adapter.send_message("wait")
        assert exc_to.value.error_code == "MUSE_TIMEOUT"
    finally:
        server.close()
        t.join(timeout=2.0)
