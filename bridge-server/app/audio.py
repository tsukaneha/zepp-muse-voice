"""Safe ffmpeg OPUS -> 16kHz mono PCM WAV decoder."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import shutil
import struct
import tempfile
from pathlib import Path
from typing import AsyncIterator, Callable

from .errors import BridgeError

logger = logging.getLogger(__name__)

_EXT_RE = re.compile(r"^[a-z0-9]{1,8}$")
_ALLOWED_FORMATS = {"opus", "ogg", "wav", "m4a", "mp3", "webm", "aac", "flac"}


def _build_ogg_crc_table() -> tuple[int, ...]:
    table: list[int] = []
    for i in range(256):
        r = i << 24
        for _ in range(8):
            if r & 0x80000000:
                r = ((r << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                r = (r << 1) & 0xFFFFFFFF
        table.append(r)
    return tuple(table)


_OGG_CRC_TABLE = _build_ogg_crc_table()


def _ogg_crc32(data: bytes) -> int:
    crc = 0
    for b in data:
        crc = ((crc << 8) ^ _OGG_CRC_TABLE[((crc >> 24) ^ b) & 0xFF]) & 0xFFFFFFFF
    return crc


def _make_ogg_page(
    payload: bytes,
    header_type: int,
    granule_pos: int,
    serial: int,
    seq: int,
) -> bytes:
    """Wrap a single packet (or small chunk) in a valid OggS page with CRC-32."""
    segments: list[int] = []
    rem = len(payload)
    while rem >= 255:
        segments.append(255)
        rem -= 255
    segments.append(rem)
    header = struct.pack(
        "<4sBBQIIIB",
        b"OggS",
        0,  # version
        header_type,
        granule_pos,
        serial,
        seq,
        0,  # CRC placeholder
        len(segments),
    )
    page_wo_crc = header + bytes(segments) + payload
    crc = _ogg_crc32(page_wo_crc)
    return page_wo_crc[:22] + struct.pack("<I", crc) + page_wo_crc[26:]


def _opus_packet_samples_48k(packet: bytes) -> int:
    """Return 48kHz sample duration of an Opus packet per RFC 6716 §3.1."""
    if not packet:
        return 960
    toc = packet[0]
    config = (toc >> 3) & 0x1F
    code = toc & 0x03
    if config <= 11:
        frame_sizes = (480, 960, 1920, 2880)  # 10, 20, 40, 60 ms
        frame_samples = frame_sizes[config & 0x03]
    elif config <= 15:
        frame_samples = 480 if (config & 0x01) == 0 else 960  # 10, 20 ms
    else:
        frame_sizes = (120, 240, 480, 960)  # 2.5, 5, 10, 20 ms
        frame_samples = frame_sizes[config & 0x03]

    if code == 0:
        return frame_samples
    if code in (1, 2):
        return frame_samples * 2
    if len(packet) >= 2:
        count = packet[1] & 0x3F
        if count > 0:
            return frame_samples * count
    return frame_samples


def _parse_zepp_opus_demo_frames(data: bytes) -> list[bytes] | None:
    """Parse Zepp OS `opus_demo` framing: [4B BE len][4B enc_final_range][len bytes]."""
    packets: list[bytes] = []
    pos = 0
    total = len(data)
    while pos < total:
        if pos + 8 > total:
            return None
        pkt_len, _final_range = struct.unpack_from(">II", data, pos)
        if pkt_len == 0 or pkt_len > 4000:
            return None
        end = pos + 8 + pkt_len
        if end > total:
            return None
        packets.append(data[pos + 8 : end])
        pos = end
    return packets if packets else None


def remux_zepp_opus_to_ogg(data: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes | None:
    """Wrap Zepp OS raw-framed Opus (`opus_demo`) bytes into RFC 7845 Ogg-Opus."""
    if not data or data.startswith(b"OggS"):
        return None
    packets = _parse_zepp_opus_demo_frames(data)
    if not packets:
        return None

    serial = 0x5A455050  # 'ZEPP'
    pre_skip = 312
    opus_head = struct.pack("<8sBBHIhB", b"OpusHead", 1, channels, pre_skip, sample_rate, 0, 0)
    vendor = b"zepp-muse-voice"
    opus_tags = struct.pack("<8sI", b"OpusTags", len(vendor)) + vendor + struct.pack("<I", 0)

    pages: list[bytes] = [
        _make_ogg_page(opus_head, 0x02, 0, serial, 0),  # BOS
        _make_ogg_page(opus_tags, 0x00, 0, serial, 1),
    ]
    granule = pre_skip
    for idx, pkt in enumerate(packets):
        granule += _opus_packet_samples_48k(pkt)
        is_last = idx == len(packets) - 1
        pages.append(_make_ogg_page(pkt, 0x04 if is_last else 0x00, granule, serial, idx + 2))
    return b"".join(pages)


class AudioDecoder:
    """Decodes uploaded audio bytes to 16kHz mono s16le WAV in an ephemeral directory."""

    def __init__(
        self,
        ffmpeg_bin: str = "ffmpeg",
        max_upload_bytes: int = 10 * 1024 * 1024,
        timeout_seconds: float = 15.0,
        cmd_builder: Callable[[Path, Path], list[str]] | None = None,
        mp3_cmd_builder: Callable[[Path, Path, str], list[str]] | None = None,
    ) -> None:
        self.ffmpeg_bin = ffmpeg_bin
        self.max_upload_bytes = max_upload_bytes
        self.timeout_seconds = timeout_seconds
        self._cmd_builder = cmd_builder
        self._mp3_cmd_builder = mp3_cmd_builder

    def is_available(self) -> bool:
        if self._cmd_builder is not None or self._mp3_cmd_builder is not None:
            return True
        return shutil.which(self.ffmpeg_bin) is not None

    def _build_mp3_cmd(self, input_path: Path, output_path: Path, bitrate: str) -> list[str]:
        if self._mp3_cmd_builder is not None:
            return self._mp3_cmd_builder(input_path, output_path, bitrate)
        return [
            self.ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(input_path),
            "-ar",
            "16000",
            "-ac",
            "1",
            "-b:a",
            bitrate,
            "-f",
            "mp3",
            str(output_path),
        ]

    async def encode_wav_to_mp3(
        self,
        wav_bytes: bytes,
        bitrate: str = "24k",
        input_ext: str = "wav",
    ) -> bytes:
        """Encode WAV/MP3 bytes to low-bitrate 16kHz mono MP3 suitable for BLE transfer."""
        if not wav_bytes:
            raise BridgeError(500, "TTS_ERROR", "TTS adapter produced empty audio bytes.")
        ext = input_ext.strip().lower().lstrip(".")
        if not _EXT_RE.match(ext) or ext not in _ALLOWED_FORMATS:
            ext = "wav"
        if self._mp3_cmd_builder is None and shutil.which(self.ffmpeg_bin) is None:
            raise BridgeError(503, "TTS_UNAVAILABLE", f"ffmpeg binary not found: {self.ffmpeg_bin!r}.")

        tmp_dir = tempfile.TemporaryDirectory(prefix="zepp_muse_tts_")
        try:
            work_dir = Path(tmp_dir.name)
            input_path = work_dir / f"tts_in.{ext}"
            output_path = work_dir / "tts_out.mp3"
            input_path.write_bytes(wav_bytes)
            cmd = self._build_mp3_cmd(input_path, output_path, bitrate)
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except FileNotFoundError as exc:
                raise BridgeError(503, "TTS_UNAVAILABLE", f"ffmpeg executable not found: {self.ffmpeg_bin!r}.") from exc

            try:
                _, stderr = await asyncio.wait_for(proc.communicate(), timeout=self.timeout_seconds)
            except asyncio.TimeoutError as exc:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
                raise BridgeError(504, "TTS_TIMEOUT", f"MP3 encoding timed out after {self.timeout_seconds:.1f}s.") from exc

            if proc.returncode != 0:
                detail = stderr.decode("utf-8", errors="replace").strip()[:300]
                raise BridgeError(500, "TTS_ERROR", f"MP3 encoding failed (exit {proc.returncode}): {detail or 'unknown'}")
            if not output_path.is_file() or output_path.stat().st_size == 0:
                raise BridgeError(500, "TTS_ERROR", "ffmpeg produced an empty MP3 file.")
            return output_path.read_bytes()
        finally:
            tmp_dir.cleanup()

    def _build_cmd(self, input_path: Path, output_path: Path) -> list[str]:
        if self._cmd_builder is not None:
            return self._cmd_builder(input_path, output_path)
        return [
            self.ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(input_path),
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(output_path),
        ]

    @contextlib.asynccontextmanager
    async def decode_to_wav(self, audio_bytes: bytes, input_format: str = "opus") -> AsyncIterator[Path]:
        """Validate, decode to 16kHz mono WAV, yield WAV path, and always remove temp files."""
        if not audio_bytes:
            raise BridgeError(400, "INVALID_AUDIO", "Uploaded audio payload is empty (0 bytes).")
        if len(audio_bytes) > self.max_upload_bytes:
            raise BridgeError(
                413,
                "PAYLOAD_TOO_LARGE",
                f"Audio payload ({len(audio_bytes)} bytes) exceeds limit ({self.max_upload_bytes} bytes).",
            )

        ext = input_format.strip().lower().lstrip(".")
        if not _EXT_RE.match(ext) or ext not in _ALLOWED_FORMATS:
            raise BridgeError(400, "INVALID_AUDIO", f"Unsupported audio format: {input_format!r}.")

        if not self.is_available():
            raise BridgeError(503, "DECODE_ERROR", f"ffmpeg binary not found: {self.ffmpeg_bin!r}.")

        tmp_dir = tempfile.TemporaryDirectory(prefix="zepp_muse_audio_")
        try:
            work_dir = Path(tmp_dir.name)
            payload_to_decode = audio_bytes
            decode_ext = ext
            remuxed = False
            if ext == "opus" and not audio_bytes.startswith(b"OggS"):
                ogg_bytes = remux_zepp_opus_to_ogg(audio_bytes)
                if ogg_bytes is not None:
                    logger.info(
                        "Remuxed Zepp opus_demo stream (%d bytes -> %d bytes Ogg-Opus)",
                        len(audio_bytes),
                        len(ogg_bytes),
                    )
                    payload_to_decode = ogg_bytes
                    decode_ext = "ogg"
                    remuxed = True

            input_path = work_dir / f"input.{decode_ext}"
            output_path = work_dir / "output_16k.wav"
            input_path.write_bytes(payload_to_decode)

            cmd = self._build_cmd(input_path, output_path)
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except FileNotFoundError as exc:
                raise BridgeError(503, "DECODE_ERROR", f"ffmpeg executable not found: {self.ffmpeg_bin!r}.") from exc

            try:
                _, stderr = await asyncio.wait_for(proc.communicate(), timeout=self.timeout_seconds)
            except asyncio.TimeoutError as exc:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
                raise BridgeError(
                    504,
                    "DECODE_TIMEOUT",
                    f"Audio decode timed out after {self.timeout_seconds:.1f}s.",
                ) from exc

            if proc.returncode != 0:
                detail = stderr.decode("utf-8", errors="replace").strip()[:300]
                head_hex = audio_bytes[:16].hex()
                raise BridgeError(
                    500,
                    "DECODE_ERROR",
                    f"ffmpeg failed (exit {proc.returncode}, size={len(audio_bytes)}, "
                    f"remuxed={remuxed}, head={head_hex}): {detail or 'unknown error'}",
                )

            if not output_path.is_file() or output_path.stat().st_size == 0:
                raise BridgeError(500, "DECODE_ERROR", "ffmpeg produced an empty WAV file.")

            yield output_path
        finally:
            tmp_dir.cleanup()
