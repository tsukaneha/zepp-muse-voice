"""Tests for AudioDecoder (ffmpeg args, cleanup, timeouts, limits)."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from app.audio import AudioDecoder, _parse_zepp_opus_demo_frames, remux_zepp_opus_to_ogg
from app.errors import BridgeError


def _write_stub_script(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "stub_ffmpeg.py"
    script.write_text(body, encoding="utf-8")
    return script


@pytest.mark.asyncio
async def test_decode_rejects_empty_and_oversized() -> None:
    decoder = AudioDecoder(max_upload_bytes=10, cmd_builder=lambda i, o: [sys.executable, "-c", ""])
    with pytest.raises(BridgeError) as exc1:
        async with decoder.decode_to_wav(b""):
            pass
    assert exc1.value.http_status == 400
    assert exc1.value.error_code == "INVALID_AUDIO"

    with pytest.raises(BridgeError) as exc2:
        async with decoder.decode_to_wav(b"01234567891"):
            pass
    assert exc2.value.http_status == 413
    assert exc2.value.error_code == "PAYLOAD_TOO_LARGE"


@pytest.mark.asyncio
async def test_decode_rejects_unsupported_format() -> None:
    decoder = AudioDecoder(cmd_builder=lambda i, o: [sys.executable, "-c", ""])
    with pytest.raises(BridgeError) as exc:
        async with decoder.decode_to_wav(b"abc", input_format="exe"):
            pass
    assert exc.value.error_code == "INVALID_AUDIO"


def test_default_ffmpeg_command_args(tmp_path: Path) -> None:
    decoder = AudioDecoder(ffmpeg_bin="ffmpeg")
    cmd = decoder._build_cmd(tmp_path / "in.opus", tmp_path / "out.wav")
    assert cmd[0] == "ffmpeg"
    assert "-ar" in cmd and "16000" in cmd
    assert "-ac" in cmd and "1" in cmd
    assert "-c:a" in cmd and "pcm_s16le" in cmd


@pytest.mark.asyncio
async def test_decode_success_and_cleanup(tmp_path: Path) -> None:
    stub = _write_stub_script(
        tmp_path,
        "import pathlib, sys; pathlib.Path(sys.argv[2]).write_bytes(b'RIFFfakewav')",
    )
    decoder = AudioDecoder(cmd_builder=lambda i, o: [sys.executable, str(stub), str(i), str(o)])
    captured_path: Path | None = None
    async with decoder.decode_to_wav(b"fake-opus", input_format="opus") as wav_path:
        captured_path = wav_path
        assert wav_path.is_file()
        assert wav_path.read_bytes() == b"RIFFfakewav"
    assert captured_path is not None
    assert not captured_path.exists()
    assert not captured_path.parent.exists()


@pytest.mark.asyncio
async def test_decode_timeout_and_error_cleanup(tmp_path: Path) -> None:
    slow = _write_stub_script(tmp_path, "import time; time.sleep(5)")
    decoder_slow = AudioDecoder(
        timeout_seconds=0.15,
        cmd_builder=lambda i, o: [sys.executable, str(slow), str(i), str(o)],
    )
    with pytest.raises(BridgeError) as exc:
        async with decoder_slow.decode_to_wav(b"fake-opus"):
            pass
    assert exc.value.http_status == 504
    assert exc.value.error_code == "DECODE_TIMEOUT"

    fail = _write_stub_script(tmp_path, "import sys; sys.stderr.write('bad data'); sys.exit(1)")
    decoder_fail = AudioDecoder(cmd_builder=lambda i, o: [sys.executable, str(fail), str(i), str(o)])
    with pytest.raises(BridgeError) as exc2:
        async with decoder_fail.decode_to_wav(b"fake-opus"):
            pass
    assert exc2.value.error_code == "DECODE_ERROR"
    assert "bad data" in exc2.value.message


@pytest.mark.asyncio
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed on test host")
async def test_real_ffmpeg_decode_roundtrip(tmp_path: Path) -> None:
    import math
    import struct
    import wave

    src_wav = tmp_path / "sample.wav"
    with wave.open(str(src_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        frames = b"".join(struct.pack("<h", int(10000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(4000))
        wf.writeframes(frames)

    decoder = AudioDecoder()
    async with decoder.decode_to_wav(src_wav.read_bytes(), input_format="wav") as out_wav:
        assert out_wav.stat().st_size > 0


def _extract_ogg_packets(ogg_bytes: bytes) -> list[bytes]:
    """Minimal Ogg page reader for test roundtrip verification."""
    packets: list[bytes] = []
    pos = 0
    while pos + 27 <= len(ogg_bytes):
        assert ogg_bytes[pos : pos + 4] == b"OggS"
        n_segs = ogg_bytes[pos + 26]
        segs = ogg_bytes[pos + 27 : pos + 27 + n_segs]
        body_start = pos + 27 + n_segs
        cur = body_start
        pkt_buf = bytearray()
        for seg_len in segs:
            pkt_buf.extend(ogg_bytes[cur : cur + seg_len])
            cur += seg_len
            if seg_len < 255:
                packets.append(bytes(pkt_buf))
                pkt_buf.clear()
        pos = cur
    return packets


def test_parse_and_remux_zepp_opus_demo() -> None:
    import struct

    pkt1 = b"\x48\x01\x02\x03"
    pkt2 = b"\x48\x04\x05"
    raw = struct.pack(">II", len(pkt1), 0x11223344) + pkt1 + struct.pack(">II", len(pkt2), 0x55667788) + pkt2
    assert _parse_zepp_opus_demo_frames(raw) == [pkt1, pkt2]

    ogg = remux_zepp_opus_to_ogg(raw)
    assert ogg is not None
    assert ogg.startswith(b"OggS")
    assert b"OpusHead" in ogg
    assert b"OpusTags" in ogg
    assert remux_zepp_opus_to_ogg(ogg) is None
    assert remux_zepp_opus_to_ogg(b"not-valid-opus-demo") is None


@pytest.mark.asyncio
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed on test host")
async def test_real_ffmpeg_zepp_opus_demo_roundtrip(tmp_path: Path) -> None:
    import math
    import struct
    import subprocess
    import wave

    src_wav = tmp_path / "tone.wav"
    with wave.open(str(src_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        frames = b"".join(struct.pack("<h", int(10000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(8000))
        wf.writeframes(frames)

    ogg_path = tmp_path / "tone.opus"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src_wav), "-c:a", "libopus", "-b:a", "24k", str(ogg_path)],
        check=True,
    )
    all_pkts = _extract_ogg_packets(ogg_path.read_bytes())
    audio_pkts = [p for p in all_pkts if not p.startswith((b"OpusHead", b"OpusTags"))]
    assert len(audio_pkts) > 5

    zepp_bytes = b"".join(struct.pack(">II", len(p), 0) + p for p in audio_pkts)
    decoder = AudioDecoder()
    async with decoder.decode_to_wav(zepp_bytes, input_format="opus") as out_wav:
        assert out_wav.stat().st_size > 1000
