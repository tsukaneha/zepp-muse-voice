"""End-to-end FastAPI integration tests using mock STT/Muse and stub decoder."""

from __future__ import annotations

import base64
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.audio import AudioDecoder
from app.config import Settings
from app.errors import BridgeError
from app.main import create_app
from app.muse.base import MuseStatusUpdate
from app.muse.mock_adapter import MockMuseAdapter
from app.stt.mock_adapter import MockSTTAdapter

AUTH_TOKEN = "test-secret-token"
AUTH_HEADERS = {"Authorization": f"Bearer {AUTH_TOKEN}"}


def _make_client(
    tmp_path: Path,
    *,
    stt_text: str = "明日の天気を教えて",
    max_upload_bytes: int = 1024 * 1024,
) -> tuple[TestClient, MockSTTAdapter, MockMuseAdapter]:
    stub = tmp_path / "stub_ffmpeg.py"
    stub.write_text(
        "import pathlib, sys; pathlib.Path(sys.argv[2]).write_bytes(b'RIFF16k')",
        encoding="utf-8",
    )
    settings = Settings(
        auth_token=AUTH_TOKEN,
        stt_backend="mock",
        muse_backend="mock",
        stt_idle_unload_seconds=0,
        max_upload_bytes=max_upload_bytes,
    )
    stt = MockSTTAdapter(fixed_text=stt_text)
    muse = MockMuseAdapter(reply_prefix="**東京**の天気: ")
    decoder = AudioDecoder(
        max_upload_bytes=max_upload_bytes,
        cmd_builder=lambda i, o: [sys.executable, str(stub), str(i), str(o)],
    )
    app = create_app(settings=settings, stt_adapter=stt, muse_adapter=muse, audio_decoder=decoder)
    return TestClient(app), stt, muse


def test_health_open_without_auth(tmp_path: Path) -> None:
    client, _, _ = _make_client(tmp_path)
    with client:
        res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["stt"]["backend"] == "mock"
    assert body["stt"]["loaded"] is False
    assert body["muse"]["backend"] == "mock"


def test_auth_required_on_api_endpoints(tmp_path: Path) -> None:
    client, _, _ = _make_client(tmp_path)
    with client:
        r1 = client.post("/api/v1/text-command", json={"text": "hello"})
        r2 = client.post(
            "/api/v1/text-command",
            json={"text": "hello"},
            headers={"Authorization": "Bearer wrong-token"},
        )
    assert r1.status_code == 401
    assert r1.json()["error_code"] == "AUTH_FAILED"
    assert r2.status_code == 401
    assert r2.json()["error_code"] == "AUTH_FAILED"


def test_text_command_formats_markdown_for_watch(tmp_path: Path) -> None:
    client, _, muse = _make_client(tmp_path)
    with client:
        res = client.post("/api/v1/text-command", json={"text": "晴れ？"}, headers=AUTH_HEADERS)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["transcript"] == "晴れ？"
    assert "**" not in body["display_text"]
    assert body["display_text"] == "東京の天気: 晴れ？"
    assert body["chunks"] == ["東京の天気: 晴れ？"]
    assert muse.calls == [("晴れ？", None)]


def test_voice_command_json_base64_and_multipart(tmp_path: Path) -> None:
    client, stt, muse = _make_client(tmp_path)
    b64 = base64.b64encode(b"fake-opus-bytes").decode("ascii")
    with client:
        r_json = client.post(
            "/api/v1/voice-command",
            json={"audio_base64": b64, "format": "opus", "filename": "voice.opus", "session_id": "s1"},
            headers=AUTH_HEADERS,
        )
        r_mp = client.post(
            "/api/v1/voice-command",
            files={"file": ("voice.opus", b"fake-opus-bytes", "audio/opus")},
            data={"session_id": "s2", "language": "ja"},
            headers=AUTH_HEADERS,
        )
    assert r_json.status_code == 200
    assert r_json.json()["status"] == "ok"
    assert r_json.json()["transcript"] == "明日の天気を教えて"
    assert r_mp.status_code == 200
    assert r_mp.json()["status"] == "ok"
    assert stt.call_count == 2
    assert len(muse.calls) == 2


def test_voice_command_empty_transcript_skips_muse(tmp_path: Path) -> None:
    client, _, muse = _make_client(tmp_path, stt_text="   ")
    b64 = base64.b64encode(b"fake-opus-bytes").decode("ascii")
    with client:
        res = client.post(
            "/api/v1/voice-command",
            json={"audio_base64": b64, "format": "opus"},
            headers=AUTH_HEADERS,
        )
    assert res.status_code == 200
    assert res.json()["status"] == "empty_transcript"
    assert muse.calls == []


def test_voice_command_invalid_base64_and_oversized(tmp_path: Path) -> None:
    client, _, _ = _make_client(tmp_path, max_upload_bytes=16)
    with client:
        r_bad = client.post(
            "/api/v1/voice-command",
            json={"audio_base64": "!!!not-base64!!!", "format": "opus"},
            headers=AUTH_HEADERS,
        )
        r_big = client.post(
            "/api/v1/voice-command",
            files={"file": ("big.opus", b"0" * 32, "audio/opus")},
            headers=AUTH_HEADERS,
        )
    assert r_bad.status_code == 400
    assert r_bad.json()["error_code"] == "INVALID_AUDIO"
    assert r_big.status_code == 413
    assert r_big.json()["error_code"] == "PAYLOAD_TOO_LARGE"


def _make_async_client(
    tmp_path: Path,
    *,
    stt_text: str = "明日の天気を教えて",
    muse_adapter: MockMuseAdapter | None = None,
) -> TestClient:
    stub = tmp_path / "stub_ffmpeg.py"
    stub.write_text(
        "import pathlib, sys; pathlib.Path(sys.argv[2]).write_bytes(b'RIFF16k')",
        encoding="utf-8",
    )
    settings = Settings(
        auth_token=AUTH_TOKEN,
        stt_backend="mock",
        muse_backend="mock",
        stt_idle_unload_seconds=0,
    )
    stt = MockSTTAdapter(fixed_text=stt_text)
    muse = muse_adapter or MockMuseAdapter(
        reply_prefix="**東京**の天気: ",
        status_sequence=[
            MuseStatusUpdate(activity_code="thinking", activity_text="考え中テスト", status_label="考え中"),
            MuseStatusUpdate(activity_code="researching", activity_text="調査中テスト", status_label="調査中"),
        ],
        status_interval_seconds=0.05,
        muse_name="MyMuse",
    )
    decoder = AudioDecoder(
        cmd_builder=lambda i, o: [sys.executable, str(stub), str(i), str(o)],
    )
    app = create_app(settings=settings, stt_adapter=stt, muse_adapter=muse, audio_decoder=decoder)
    return TestClient(app)


def _poll_until_done(client: TestClient, job_id: str, timeout_s: float = 3.0) -> list[dict]:
    snapshots: list[dict] = []
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        res = client.get(f"/api/v1/jobs/{job_id}", headers=AUTH_HEADERS)
        assert res.status_code == 200
        body = res.json()
        snapshots.append(body)
        if body["status"] != "running":
            return snapshots
        time.sleep(0.02)
    raise AssertionError(f"Job {job_id} did not finish within {timeout_s}s: {snapshots}")


def test_voice_command_async_and_job_polling(tmp_path: Path) -> None:
    client = _make_async_client(tmp_path)
    b64 = base64.b64encode(b"fake-opus-bytes").decode("ascii")
    with client:
        start = client.post(
            "/api/v1/voice-command/async",
            json={"audio_base64": b64, "format": "opus"},
            headers=AUTH_HEADERS,
        )
        assert start.status_code == 200
        start_body = start.json()
        assert start_body["status"] == "running"
        assert start_body["job_id"].startswith("job_")
        assert start_body["transcript"] == "明日の天気を教えて"
        assert start_body["muse_name"] == "MyMuse"

        snapshots = _poll_until_done(client, start_body["job_id"])
        final = snapshots[-1]
        assert final["status"] == "ok"
        assert final["stage"] == "done"
        assert final["display_text"] == "東京の天気: 明日の天気を教えて"
        assert any(s.get("muse_status_label") in ("考え中", "調査中") for s in snapshots)

        missing = client.get("/api/v1/jobs/job_does_not_exist", headers=AUTH_HEADERS)
        assert missing.status_code == 404
        assert missing.json()["error_code"] == "JOB_NOT_FOUND"


def test_voice_command_async_empty_transcript(tmp_path: Path) -> None:
    client = _make_async_client(tmp_path, stt_text="   ")
    b64 = base64.b64encode(b"fake-opus-bytes").decode("ascii")
    with client:
        res = client.post(
            "/api/v1/voice-command/async",
            json={"audio_base64": b64, "format": "opus"},
            headers=AUTH_HEADERS,
        )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "empty_transcript"
    assert body["job_id"] is None


def test_text_command_async_and_error_propagation(tmp_path: Path) -> None:
    client_ok = _make_async_client(tmp_path)
    with client_ok:
        start = client_ok.post("/api/v1/text-command/async", json={"text": "晴れ？"}, headers=AUTH_HEADERS)
        assert start.status_code == 200
        final = _poll_until_done(client_ok, start.json()["job_id"])[-1]
        assert final["status"] == "ok"
        assert final["display_text"] == "東京の天気: 晴れ？"

    failing_muse = MockMuseAdapter(error=BridgeError(502, "MUSE_ERROR", "mock boom"), muse_name="MyMuse")
    client_err = _make_async_client(tmp_path, muse_adapter=failing_muse)
    with client_err:
        start = client_err.post("/api/v1/text-command/async", json={"text": "失敗"}, headers=AUTH_HEADERS)
        assert start.status_code == 200
        final = _poll_until_done(client_err, start.json()["job_id"])[-1]
        assert final["status"] == "error"
        assert final["error_code"] == "MUSE_ERROR"
        assert "mock boom" in final["error_message"]


def test_text_command_async_exposes_text_during_tts_stage(tmp_path: Path) -> None:
    from app.tts.adapters import MockTTSAdapter

    stub = tmp_path / "stub_ffmpeg.py"
    stub.write_text(
        "import pathlib, sys; pathlib.Path(sys.argv[2]).write_bytes(b'RIFF16k')",
        encoding="utf-8",
    )
    settings = Settings(
        auth_token=AUTH_TOKEN,
        stt_backend="mock",
        muse_backend="mock",
        tts_enabled=True,
        tts_backend="mock",
        stt_idle_unload_seconds=0,
    )
    decoder = AudioDecoder(cmd_builder=lambda i, o: [sys.executable, str(stub), str(i), str(o)])
    app = create_app(
        settings=settings,
        stt_adapter=MockSTTAdapter(fixed_text="テスト"),
        muse_adapter=MockMuseAdapter(reply_prefix="**回答**: ", muse_name="MyMuse"),
        audio_decoder=decoder,
        tts_adapter=MockTTSAdapter(audio_bytes=b"ID3delayed", delay_seconds=0.18),
    )
    with TestClient(app) as client:
        start = client.post(
            "/api/v1/text-command/async",
            json={"text": "先行表示", "tts": True},
            headers=AUTH_HEADERS,
        )
        assert start.status_code == 200
        snapshots = _poll_until_done(client, start.json()["job_id"], timeout_s=3.0)

    tts_snapshots = [s for s in snapshots if s["status"] == "running" and s["stage"] == "tts"]
    assert tts_snapshots, f"Expected running tts stage snapshot, got: {snapshots}"
    assert tts_snapshots[0]["display_text"] == "回答: 先行表示"
    assert tts_snapshots[0]["chunks"] == ["回答: 先行表示"]
    assert tts_snapshots[0]["reply_audio_base64"] is None

    final = snapshots[-1]
    assert final["status"] == "ok"
    assert final["tts_status"] == "ok"
    assert base64.b64decode(final["reply_audio_base64"]) == b"ID3delayed"


def test_english_language_localization_on_async_and_empty_transcript(tmp_path: Path) -> None:
    client_empty = _make_async_client(tmp_path, stt_text="   ")
    b64 = base64.b64encode(b"fake-opus-bytes").decode("ascii")
    with client_empty:
        res = client_empty.post(
            "/api/v1/voice-command/async",
            json={"audio_base64": b64, "format": "opus", "language": "en"},
            headers=AUTH_HEADERS,
        )
    assert res.status_code == 200
    assert res.json()["status"] == "empty_transcript"
    assert res.json()["display_text"] == "Could not recognize speech."

    client_en = _make_async_client(tmp_path)
    with client_en:
        start = client_en.post(
            "/api/v1/text-command/async",
            json={"text": "Hello", "language": "en"},
            headers=AUTH_HEADERS,
        )
        assert start.status_code == 200
        assert start.json()["muse_status_label"] == "Sending"
        snapshots = _poll_until_done(client_en, start.json()["job_id"])
    assert any(s.get("muse_status_label") in ("Thinking", "Researching") for s in snapshots)
    assert snapshots[-1]["status"] == "ok"
    assert snapshots[-1]["muse_status_label"] == "Done"
