"""Tests for STTManager (lazy load, serialization, idle unload) and GPU safety defaults."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.config import Settings
from app.errors import BridgeError
from app.stt.faster_whisper_adapter import FasterWhisperAdapter
from app.stt.manager import STTManager
from app.stt.mock_adapter import MockSTTAdapter


def test_float16_blocked_by_default_on_turing() -> None:
    with pytest.raises(ValueError, match="float16"):
        Settings(stt_backend="faster_whisper", stt_compute_type="float16", stt_allow_unsafe_float16=False)

    cfg = Settings(stt_backend="faster_whisper", stt_compute_type="float16", stt_allow_unsafe_float16=True)
    assert cfg.stt_compute_type == "float16"

    with pytest.raises(ValueError, match="float16"):
        FasterWhisperAdapter(compute_type="float16", allow_unsafe_float16=False)


def test_cuda_init_failure_policy(tmp_path: Path) -> None:
    wav = tmp_path / "dummy.wav"
    wav.write_bytes(b"data")

    def fail_cuda_factory(model_size: str, device: str, compute_type: str):
        if device == "cuda":
            raise RuntimeError("CUDA out of memory")
        class _DummyModel:
            def transcribe(self, path, **kwargs):
                class _Seg:
                    text = "CPUフォールバック成功"
                class _Info:
                    duration = 1.0
                    language = "ja"
                return [_Seg()], _Info()
        return _DummyModel()

    strict = FasterWhisperAdapter(
        device="cuda",
        fallback_to_cpu=False,
        model_factory=fail_cuda_factory,
        cuda_probe=lambda: True,
    )
    with pytest.raises(BridgeError) as exc:
        strict.transcribe_sync(wav)
    assert exc.value.http_status == 503
    assert exc.value.error_code == "STT_UNAVAILABLE"

    relaxed = FasterWhisperAdapter(
        device="cuda",
        fallback_to_cpu=True,
        model_factory=fail_cuda_factory,
        cuda_probe=lambda: True,
    )
    res = relaxed.transcribe_sync(wav)
    assert res.text == "CPUフォールバック成功"
    assert relaxed.active_device == "cpu"
    assert relaxed.status()["compute_type"] == "int8"
    relaxed.unload_sync()
    assert not relaxed.is_loaded()


@pytest.mark.asyncio
async def test_stt_manager_lazy_load_and_serialization(tmp_path: Path) -> None:
    wav = tmp_path / "dummy.wav"
    wav.write_bytes(b"data")
    adapter = MockSTTAdapter(fixed_text="こんにちは", delay_seconds=0.08)
    mgr = STTManager(adapter, idle_unload_seconds=0, timeout_seconds=5.0)
    await mgr.start()
    try:
        assert not adapter.is_loaded()
        assert adapter.load_count == 0

        results = await asyncio.gather(
            mgr.transcribe(wav),
            mgr.transcribe(wav),
            mgr.transcribe(wav),
        )
        assert [r.text for r in results] == ["こんにちは"] * 3
        assert adapter.load_count == 1
        assert adapter.call_count == 3
        assert adapter.max_in_flight == 1
        assert adapter.is_loaded()
    finally:
        await mgr.stop()
    assert adapter.unload_count == 1
    assert not adapter.is_loaded()


@pytest.mark.asyncio
async def test_stt_manager_idle_auto_unload(tmp_path: Path) -> None:
    wav = tmp_path / "dummy.wav"
    wav.write_bytes(b"data")
    adapter = MockSTTAdapter(fixed_text="自動解放テスト")
    mgr = STTManager(adapter, idle_unload_seconds=0.15, timeout_seconds=5.0)
    await mgr.start()
    try:
        await mgr.transcribe(wav)
        assert adapter.is_loaded()
        await asyncio.sleep(0.35)
        assert not adapter.is_loaded()
        assert adapter.unload_count == 1
    finally:
        await mgr.stop()


@pytest.mark.asyncio
async def test_stt_manager_timeout(tmp_path: Path) -> None:
    wav = tmp_path / "dummy.wav"
    wav.write_bytes(b"data")
    adapter = MockSTTAdapter(delay_seconds=0.5)
    mgr = STTManager(adapter, idle_unload_seconds=0, timeout_seconds=0.05)
    await mgr.start()
    try:
        with pytest.raises(BridgeError) as exc:
            await mgr.transcribe(wav)
        assert exc.value.http_status == 504
        assert exc.value.error_code == "STT_TIMEOUT"
    finally:
        await mgr.stop()


@pytest.mark.asyncio
async def test_stt_manager_startup_preload() -> None:
    adapter = MockSTTAdapter(fixed_text="常駐テスト")
    mgr = STTManager(adapter, idle_unload_seconds=0, timeout_seconds=5.0, preload_on_startup=True)
    await mgr.start()
    try:
        for _ in range(40):
            if adapter.is_loaded():
                break
            await asyncio.sleep(0.01)
        assert adapter.is_loaded()
        assert adapter.load_count == 1
    finally:
        await mgr.stop()


def test_faster_whisper_passes_fast_decode_options(tmp_path: Path) -> None:
    wav = tmp_path / "dummy.wav"
    wav.write_bytes(b"data")
    captured: dict = {}

    def dummy_factory(model_size: str, device: str, compute_type: str):
        class _DummyModel:
            def transcribe(self, path, **kwargs):
                captured.update(kwargs)

                class _Seg:
                    text = "高速設定OK"

                class _Info:
                    duration = 1.0
                    language = "ja"

                return [_Seg()], _Info()

        return _DummyModel()

    adapter = FasterWhisperAdapter(
        device="cpu",
        compute_type="int8",
        beam_size=1,
        without_timestamps=True,
        condition_on_previous_text=False,
        model_factory=dummy_factory,
        cuda_probe=lambda: False,
    )
    res = adapter.transcribe_sync(wav)
    assert res.text == "高速設定OK"
    assert captured["beam_size"] == 1
    assert captured["without_timestamps"] is True
    assert captured["condition_on_previous_text"] is False
