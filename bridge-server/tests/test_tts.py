"""Tests for CPU-friendly TTS adapters, MP3 encoding, graceful degrade, and API integration."""

from __future__ import annotations

import base64
import json
import math
import shutil
import struct
import sys
import threading
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.audio import AudioDecoder
from app.config import Settings
from app.errors import BridgeError
from app.main import create_app
from app.muse.mock_adapter import MockMuseAdapter
from app.stt.mock_adapter import MockSTTAdapter
from app.tts.adapters import (
    DisabledTTSAdapter,
    MockTTSAdapter,
    PiperTTSAdapter,
    VoicevoxTTSAdapter,
)
from app.tts.service import TTSService, trim_for_tts

AUTH_TOKEN = "test-tts-token"
AUTH_HEADERS = {"Authorization": f"Bearer {AUTH_TOKEN}"}


def _make_sample_wav_bytes(tmp_path: Path) -> bytes:
    wav_path = tmp_path / "tone.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        frames = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(4000))
        wf.writeframes(frames)
    return wav_path.read_bytes()


def test_trim_for_tts_prefers_sentence_boundary() -> None:
    text = "今日は晴れです。明日は少し曇る見込みです。週末は雨の可能性があります。"
    trimmed = trim_for_tts(text, max_chars=25)
    assert trimmed.endswith("。")
    assert len(trimmed) <= 25

    en_text = "Tomorrow will be sunny. Winds stay light in the afternoon. Expect cool air tonight."
    en_trimmed = trim_for_tts(en_text, max_chars=35)
    assert en_trimmed.endswith(".")
    assert len(en_trimmed) <= 35


def test_edge_tts_voice_selection_by_language() -> None:
    from app.tts.adapters import EdgeTTSAdapter

    adapter = EdgeTTSAdapter(voice="ja-JP-NanamiNeural", voice_en="en-US-AriaNeural")
    assert adapter.resolve_voice("ja") == "ja-JP-NanamiNeural"
    assert adapter.resolve_voice("en") == "en-US-AriaNeural"
    assert adapter.resolve_voice("en-US") == "en-US-AriaNeural"
    assert adapter.resolve_voice(None) == "ja-JP-NanamiNeural"


@pytest.mark.asyncio
async def test_tts_service_disabled_skipped_and_graceful_degrade() -> None:
    disabled = TTSService(DisabledTTSAdapter(), enabled=False)
    out_off = await disabled.synthesize_reply("テスト")
    assert out_off.status == "disabled"

    mock_ok = MockTTSAdapter(audio_bytes=b"MP3DATA")
    svc_ok = TTSService(mock_ok, enabled=True, max_chars=100, max_audio_bytes=100)
    out_skip = await svc_ok.synthesize_reply("   ")
    assert out_skip.status == "skipped"
    out_req_off = await svc_ok.synthesize_reply("テスト", requested=False)
    assert out_req_off.status == "disabled"

    out_ok = await svc_ok.synthesize_reply("Hello.", language="en")
    assert out_ok.status == "ok"
    assert out_ok.audio_format == "mp3"
    assert out_ok.audio_bytes == 7
    assert base64.b64decode(out_ok.audio_base64 or "") == b"MP3DATA"
    assert mock_ok.languages[-1] == "en"

    # Size cap exceeded degrades cleanly
    svc_tiny = TTSService(MockTTSAdapter(audio_bytes=b"0" * 50), enabled=True, max_audio_bytes=10)
    out_big = await svc_tiny.synthesize_reply("長い音声")
    assert out_big.status == "error"
    assert "exceeds limit" in (out_big.error_message or "")

    # Timeout degrades cleanly
    svc_slow = TTSService(MockTTSAdapter(delay_seconds=0.5), enabled=True, timeout_seconds=0.05)
    out_timeout = await svc_slow.synthesize_reply("遅い")
    assert out_timeout.status == "error"
    assert "timed out" in (out_timeout.error_message or "")

    # Adapter exception degrades cleanly
    svc_err = TTSService(MockTTSAdapter(error=BridgeError(502, "TTS_ERROR", "boom")), enabled=True)
    out_err = await svc_err.synthesize_reply("失敗")
    assert out_err.status == "error"
    assert out_err.error_message == "boom"


@pytest.mark.asyncio
async def test_piper_adapter_with_stub_subprocess(tmp_path: Path) -> None:
    model = tmp_path / "ja_voice.onnx"
    model.write_bytes(b"onnx")
    piper_stub = tmp_path / "stub_piper.py"
    piper_stub.write_text(
        "import pathlib, sys\n"
        "text = sys.stdin.read()\n"
        "out = sys.argv[sys.argv.index('--output_file') + 1]\n"
        "pathlib.Path(out).write_bytes(b'RIFF' + text.encode('utf-8'))\n",
        encoding="utf-8",
    )
    mp3_stub = tmp_path / "stub_mp3.py"
    mp3_stub.write_text("import pathlib, sys; pathlib.Path(sys.argv[2]).write_bytes(b'ID3mp3')", encoding="utf-8")
    decoder = AudioDecoder(mp3_cmd_builder=lambda i, o, br: [sys.executable, str(mp3_stub), str(i), str(o), br])
    adapter = PiperTTSAdapter(
        audio_decoder=decoder,
        model_path=str(model),
        cmd_prefix=[sys.executable, str(piper_stub)],
    )
    assert adapter.status()["ready"] is True
    res = await adapter.synthesize("テスト音声")
    assert res.audio_format == "mp3"
    assert res.audio_bytes == b"ID3mp3"


@pytest.mark.asyncio
async def test_voicevox_adapter_with_local_stub_server(tmp_path: Path) -> None:
    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            if self.path.startswith("/audio_query"):
                body = json.dumps({"accent_phrases": [], "speedScale": 1.0}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path.startswith("/synthesis"):
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.end_headers()
                self.wfile.write(b"RIFFfakevoicevox")
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        mp3_stub = tmp_path / "stub_mp3.py"
        mp3_stub.write_text("import pathlib, sys; pathlib.Path(sys.argv[2]).write_bytes(b'ID3vv')", encoding="utf-8")
        decoder = AudioDecoder(mp3_cmd_builder=lambda i, o, br: [sys.executable, str(mp3_stub), str(i), str(o), br])
        adapter = VoicevoxTTSAdapter(audio_decoder=decoder, base_url=f"http://127.0.0.1:{port}", speaker=1)
        res = await adapter.synthesize("こんにちは")
        assert res.audio_format == "mp3"
        assert res.audio_bytes == b"ID3vv"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.asyncio
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed on test host")
async def test_real_ffmpeg_wav_to_mp3_roundtrip(tmp_path: Path) -> None:
    wav_bytes = _make_sample_wav_bytes(tmp_path)
    decoder = AudioDecoder()
    mp3_bytes = await decoder.encode_wav_to_mp3(wav_bytes, bitrate="24k")
    assert len(mp3_bytes) > 100


def test_api_tts_enabled_disabled_and_graceful_degrade(tmp_path: Path) -> None:
    stub = tmp_path / "stub_ffmpeg.py"
    stub.write_text("import pathlib, sys; pathlib.Path(sys.argv[2]).write_bytes(b'RIFF16k')", encoding="utf-8")
    decoder = AudioDecoder(cmd_builder=lambda i, o: [sys.executable, str(stub), str(i), str(o)])
    settings = Settings(
        auth_token=AUTH_TOKEN,
        stt_backend="mock",
        muse_backend="mock",
        tts_enabled=True,
        tts_backend="mock",
        stt_idle_unload_seconds=0,
    )
    mock_tts = MockTTSAdapter(audio_bytes=b"ID3api_reply")
    app = create_app(
        settings=settings,
        stt_adapter=MockSTTAdapter(fixed_text="今日は寒い？"),
        muse_adapter=MockMuseAdapter(reply_prefix="回答: "),
        audio_decoder=decoder,
        tts_adapter=mock_tts,
    )
    with TestClient(app) as client:
        h = client.get("/health").json()
        assert h["tts"]["enabled"] is True
        assert h["tts"]["backend"] == "mock"
        assert h["tts"]["ready"] is True

        r_on = client.post("/api/v1/text-command", json={"text": "テスト", "tts": True}, headers=AUTH_HEADERS)
        assert r_on.status_code == 200
        body = r_on.json()
        assert body["tts_status"] == "ok"
        assert body["reply_audio_format"] == "mp3"
        assert base64.b64decode(body["reply_audio_base64"]) == b"ID3api_reply"

        r_off = client.post("/api/v1/text-command", json={"text": "テスト", "tts": False}, headers=AUTH_HEADERS)
        assert r_off.status_code == 200
        assert r_off.json()["tts_status"] == "disabled"
        assert r_off.json()["reply_audio_base64"] is None

        # Simulate TTS failure: text response must still return 200 ok
        mock_tts.error = RuntimeError("speaker down")
        r_deg = client.post(
            "/api/v1/voice-command",
            json={"audio_base64": base64.b64encode(b"opus").decode("ascii"), "format": "opus", "tts": True},
            headers=AUTH_HEADERS,
        )
        assert r_deg.status_code == 200
        deg = r_deg.json()
        assert deg["status"] == "ok"
        assert deg["display_text"] == "回答: 今日は寒い？"
        assert deg["tts_status"] == "error"
        assert "speaker down" in (deg["tts_error"] or "")
