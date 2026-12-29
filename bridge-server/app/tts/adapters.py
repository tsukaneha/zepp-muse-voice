"""Pluggable CPU TTS adapter implementations (disabled, mock, piper, voicevox, edge_tts)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..audio import AudioDecoder
from ..errors import BridgeError
from .base import TTSAdapter, TTSResult


class DisabledTTSAdapter(TTSAdapter):
    """No-op adapter when TTS is disabled."""

    async def synthesize(self, text: str, language: str | None = None) -> TTSResult:
        raise BridgeError(503, "TTS_DISABLED", "TTS backend is disabled.")

    def status(self) -> dict[str, Any]:
        return {"backend": "disabled", "ready": False, "voice": None}


class MockTTSAdapter(TTSAdapter):
    """Deterministic stub adapter for offline tests."""

    def __init__(
        self,
        audio_bytes: bytes = b"ID3\x03\x00\x00\x00\x00\x00\x00mockmp3data",
        audio_format: str = "mp3",
        delay_seconds: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        self.audio_bytes = audio_bytes
        self.audio_format = audio_format
        self.delay_seconds = delay_seconds
        self.error = error
        self.calls: list[str] = []
        self.languages: list[str | None] = []

    async def synthesize(self, text: str, language: str | None = None) -> TTSResult:
        self.calls.append(text)
        self.languages.append(language)
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.error is not None:
            raise self.error
        return TTSResult(audio_bytes=self.audio_bytes, audio_format=self.audio_format)

    def status(self) -> dict[str, Any]:
        return {"backend": "mock", "ready": True, "voice": "mock-ja"}


class PiperTTSAdapter(TTSAdapter):
    """Runs local Piper binary on CPU and transcodes WAV -> low-bitrate mono MP3."""

    def __init__(
        self,
        audio_decoder: AudioDecoder,
        binary: str = "piper",
        model_path: str = "",
        bitrate: str = "24k",
        timeout_seconds: float = 15.0,
        cmd_prefix: list[str] | None = None,
    ) -> None:
        self.audio_decoder = audio_decoder
        self.binary = binary
        self.model_path = model_path
        self.bitrate = bitrate
        self.timeout_seconds = timeout_seconds
        self._cmd_prefix = cmd_prefix

    def _build_cmd(self, out_wav: Path) -> list[str]:
        base = list(self._cmd_prefix) if self._cmd_prefix is not None else [self.binary]
        return [*base, "--model", self.model_path, "--output_file", str(out_wav)]

    async def synthesize(self, text: str, language: str | None = None) -> TTSResult:
        if not self.model_path:
            raise BridgeError(503, "TTS_UNAVAILABLE", "TTS_PIPER_MODEL is not configured.")
        if self._cmd_prefix is None and shutil.which(self.binary) is None:
            raise BridgeError(503, "TTS_UNAVAILABLE", f"Piper binary not found: {self.binary!r}.")

        tmp_dir = tempfile.TemporaryDirectory(prefix="zepp_muse_piper_")
        try:
            out_wav = Path(tmp_dir.name) / "piper.wav"
            cmd = self._build_cmd(out_wav)
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                _, stderr = await asyncio.wait_for(
                    proc.communicate(input=text.encode("utf-8")),
                    timeout=self.timeout_seconds,
                )
            except asyncio.TimeoutError as exc:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
                raise BridgeError(504, "TTS_TIMEOUT", "Piper synthesis timed out.") from exc

            if proc.returncode != 0:
                detail = stderr.decode("utf-8", errors="replace").strip()[:240]
                raise BridgeError(502, "TTS_ERROR", f"Piper failed (exit {proc.returncode}): {detail or 'unknown'}")
            if not out_wav.is_file() or out_wav.stat().st_size == 0:
                raise BridgeError(502, "TTS_ERROR", "Piper produced an empty WAV file.")

            mp3_bytes = await self.audio_decoder.encode_wav_to_mp3(out_wav.read_bytes(), bitrate=self.bitrate)
            return TTSResult(audio_bytes=mp3_bytes, audio_format="mp3")
        finally:
            tmp_dir.cleanup()

    def status(self) -> dict[str, Any]:
        bin_ok = self._cmd_prefix is not None or shutil.which(self.binary) is not None
        model_ok = bool(self.model_path) and Path(self.model_path).is_file()
        voice = Path(self.model_path).name if self.model_path else None
        return {"backend": "piper", "ready": bin_ok and model_ok, "voice": voice}


class VoicevoxTTSAdapter(TTSAdapter):
    """Calls local VOICEVOX Engine HTTP API (stdlib urllib) and transcodes WAV -> MP3."""

    def __init__(
        self,
        audio_decoder: AudioDecoder,
        base_url: str = "http://127.0.0.1:50021",
        speaker: int = 1,
        bitrate: str = "24k",
        timeout_seconds: float = 15.0,
    ) -> None:
        self.audio_decoder = audio_decoder
        self.base_url = base_url.rstrip("/")
        self.speaker = speaker
        self.bitrate = bitrate
        self.timeout_seconds = timeout_seconds

    def _call_voicevox_sync(self, text: str) -> bytes:
        qs = urllib.parse.urlencode({"text": text, "speaker": str(self.speaker)})
        q_req = urllib.request.Request(f"{self.base_url}/audio_query?{qs}", method="POST")
        try:
            with urllib.request.urlopen(q_req, timeout=self.timeout_seconds) as resp:
                query_json = resp.read()
            # Ensure valid JSON before synthesis call
            json.loads(query_json.decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise BridgeError(502, "TTS_ERROR", f"VOICEVOX audio_query failed: {exc}") from exc

        s_qs = urllib.parse.urlencode({"speaker": str(self.speaker)})
        s_req = urllib.request.Request(
            f"{self.base_url}/synthesis?{s_qs}",
            data=query_json,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(s_req, timeout=self.timeout_seconds) as resp:
                return resp.read()
        except (urllib.error.URLError, TimeoutError) as exc:
            raise BridgeError(502, "TTS_ERROR", f"VOICEVOX synthesis failed: {exc}") from exc

    async def synthesize(self, text: str, language: str | None = None) -> TTSResult:
        wav_bytes = await asyncio.to_thread(self._call_voicevox_sync, text)
        mp3_bytes = await self.audio_decoder.encode_wav_to_mp3(wav_bytes, bitrate=self.bitrate)
        return TTSResult(audio_bytes=mp3_bytes, audio_format="mp3")

    def status(self) -> dict[str, Any]:
        return {
            "backend": "voicevox",
            "ready": bool(self.base_url),
            "voice": f"speaker:{self.speaker}",
        }


class EdgeTTSAdapter(TTSAdapter):
    """Edge-TTS backend returning 16kHz mono low-bitrate MP3 for watch playback."""

    def __init__(
        self,
        voice: str = "ja-JP-NanamiNeural",
        voice_en: str = "en-US-AriaNeural",
        audio_decoder: AudioDecoder | None = None,
        bitrate: str = "24k",
    ) -> None:
        self.voice = voice
        self.voice_en = voice_en
        self.audio_decoder = audio_decoder
        self.bitrate = bitrate

    def resolve_voice(self, language: str | None = None) -> str:
        raw = (language or "").strip().lower()
        if raw.startswith("en") and self.voice_en:
            return self.voice_en
        return self.voice

    async def synthesize(self, text: str, language: str | None = None) -> TTSResult:
        try:
            import edge_tts  # type: ignore
        except ImportError as exc:
            raise BridgeError(
                503,
                "TTS_UNAVAILABLE",
                "edge-tts package is not installed. Install edge-tts or pick another TTS_BACKEND.",
            ) from exc

        selected_voice = self.resolve_voice(language)
        communicate = edge_tts.Communicate(text, selected_voice)
        buf = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                buf.extend(chunk.get("data") or b"")
        if not buf:
            raise BridgeError(502, "TTS_ERROR", "edge-tts returned empty audio.")
        audio_bytes = bytes(buf)
        if self.audio_decoder is not None and self.audio_decoder.is_available():
            audio_bytes = await self.audio_decoder.encode_wav_to_mp3(
                audio_bytes,
                bitrate=self.bitrate,
                input_ext="mp3",
            )
        return TTSResult(audio_bytes=audio_bytes, audio_format="mp3")

    def status(self) -> dict[str, Any]:
        try:
            import importlib.util

            installed = importlib.util.find_spec("edge_tts") is not None
        except Exception:
            installed = False
        return {"backend": "edge_tts", "ready": installed, "voice": self.voice}
