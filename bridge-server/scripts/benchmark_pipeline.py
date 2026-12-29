#!/usr/bin/env python3
"""End-to-end latency benchmark for zepp-muse-voice bridge-server pipeline.

Measures:
  1. Audio decoding (Opus -> 16kHz mono WAV via AudioDecoder)
  2. faster-whisper STT across (model, compute_type, decode profile) + VRAM MiB
  3. edge-tts synthesis + optional ffmpeg transcode (raw vs 24k vs 16k) + BLE estimate
  4. Real Meta Muse RTT over musegadget.sock (first_status, first_delta, done)
  5. Baseline E2E breakdown table (including average 750ms polling delay)
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import gc
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Ensure app.* is importable when executed via stdin (`python3 -`)
if "/app" not in sys.path and Path("/app/app").is_dir():
    sys.path.insert(0, "/app")

from app.audio import AudioDecoder
from app.muse.base import MuseStatusUpdate
from app.muse.musegadget_adapter import MuseGadgetAdapter

SAMPLE_COMMAND_TEXT = "明日の東京の天気を簡単に教えて"
TTS_SHORT_TEXT = "明日の東京は晴れ、最高気温は18度の予報です。"
TTS_MEDIUM_TEXT = (
    "明日の東京はおおむね晴れの予報です。最高気温は18度、最低気温は9度前後で、"
    "昼間は過ごしやすい陽気になりそうです。朝晩は少し冷え込みますので、"
    "薄手の上着を持って出かけると安心です。降水確率は午前・午後ともに10パーセント以下です。"
)
MUSE_PROMPTS = [
    "一言で挨拶して",
    "日本の首都を10文字以内で答えて",
]
STT_PROFILES: list[tuple[str, dict[str, Any]]] = [
    (
        "baseline",
        {
            "beam_size": 5,
            "vad_filter": True,
            "without_timestamps": False,
            "condition_on_previous_text": True,
        },
    ),
    (
        "fast_vad",
        {
            "beam_size": 1,
            "vad_filter": True,
            "without_timestamps": True,
            "condition_on_previous_text": False,
        },
    ),
    (
        "fast_novad",
        {
            "beam_size": 1,
            "vad_filter": False,
            "without_timestamps": True,
            "condition_on_previous_text": False,
        },
    ),
]


@dataclass
class DecodeBench:
    opus_bytes: int
    wav_bytes: int
    avg_ms: float
    min_ms: float
    max_ms: float


@dataclass
class SttBench:
    model: str
    compute_type: str
    profile: str
    load_s: float
    vram_mib: int | None
    first_ms: float
    warm_ms: float
    text: str
    error: str | None = None


@dataclass
class TtsBench:
    label: str
    variant: str
    edge_ms: float
    ffmpeg_ms: float
    total_ms: float
    mp3_bytes: int
    b64_bytes: int
    ble_est_s: float


@dataclass
class MuseBench:
    prompt: str
    first_status_ms: float | None
    first_delta_ms: float | None
    done_ms: float
    status_events: int
    reply_chars: int
    reply_preview: str
    error: str | None = None


def query_vram_used_mib() -> int | None:
    if shutil.which("nvidia-smi") is None:
        return None
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        first = out.decode("utf-8", errors="replace").strip().splitlines()[0]
        return int(first.strip())
    except Exception:
        return None


def cleanup_cuda() -> None:
    gc.collect()
    torch_mod = sys.modules.get("torch")
    if torch_mod is not None:
        cuda_mod = getattr(torch_mod, "cuda", None)
        if cuda_mod is not None and cuda_mod.is_available():
            cuda_mod.empty_cache()


async def synthesize_edge_mp3(text: str, voice: str) -> bytes:
    import edge_tts  # type: ignore

    communicate = edge_tts.Communicate(text, voice)
    buf = bytearray()
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio":
            buf.extend(chunk.get("data") or b"")
    if not buf:
        raise RuntimeError("edge-tts returned empty audio")
    return bytes(buf)


def convert_to_opus(mp3_bytes: bytes, out_opus: Path) -> bytes:
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
        tf.write(mp3_bytes)
        in_path = tf.name
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                in_path,
                "-ar",
                "16000",
                "-ac",
                "1",
                "-c:a",
                "libopus",
                "-b:a",
                "24k",
                str(out_opus),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
        )
        return out_opus.read_bytes()
    finally:
        try:
            os.unlink(in_path)
        except OSError:
            pass


async def bench_decode(decoder: AudioDecoder, opus_bytes: bytes, out_wav: Path, runs: int) -> DecodeBench:
    timings: list[float] = []
    wav_data = b""
    for _ in range(runs):
        t0 = time.perf_counter()
        async with decoder.decode_to_wav(opus_bytes, input_format="opus") as wav_path:
            wav_data = wav_path.read_bytes()
            timings.append((time.perf_counter() - t0) * 1000.0)
    out_wav.write_bytes(wav_data)
    return DecodeBench(
        opus_bytes=len(opus_bytes),
        wav_bytes=len(wav_data),
        avg_ms=statistics.mean(timings),
        min_ms=min(timings),
        max_ms=max(timings),
    )


def bench_stt(
    models: list[str],
    compute_types: list[str],
    device: str,
    language: str,
    wav_path: Path,
    runs: int,
) -> list[SttBench]:
    from faster_whisper import WhisperModel  # type: ignore

    results: list[SttBench] = []
    base_vram = query_vram_used_mib()
    print(f"\n[STT] Base VRAM before loading: {base_vram} MiB", flush=True)

    for model_name in models:
        for compute_type in compute_types:
            model = None
            try:
                t_load = time.perf_counter()
                model = WhisperModel(model_name, device=device, compute_type=compute_type)
                load_s = time.perf_counter() - t_load
                vram_mib = query_vram_used_mib()
                print(
                    f"[STT] Loaded {model_name} / {compute_type} in {load_s:.2f}s (VRAM: {vram_mib} MiB)",
                    flush=True,
                )
                for prof_name, prof_kwargs in STT_PROFILES:
                    times_ms: list[float] = []
                    last_text = ""
                    for _ in range(max(1, runs)):
                        t0 = time.perf_counter()
                        kwargs = dict(prof_kwargs)
                        if kwargs.get("vad_filter"):
                            kwargs["vad_parameters"] = {"min_silence_duration_ms": 500}
                        segments, _info = model.transcribe(str(wav_path), language=language, **kwargs)
                        last_text = "".join(seg.text for seg in segments).strip()
                        times_ms.append((time.perf_counter() - t0) * 1000.0)
                    first_ms = times_ms[0]
                    warm_ms = statistics.mean(times_ms[1:]) if len(times_ms) > 1 else times_ms[0]
                    results.append(
                        SttBench(
                            model=model_name,
                            compute_type=compute_type,
                            profile=prof_name,
                            load_s=load_s,
                            vram_mib=vram_mib,
                            first_ms=first_ms,
                            warm_ms=warm_ms,
                            text=last_text,
                        )
                    )
            except Exception as exc:
                results.append(
                    SttBench(
                        model=model_name,
                        compute_type=compute_type,
                        profile="load_error",
                        load_s=0.0,
                        vram_mib=query_vram_used_mib(),
                        first_ms=0.0,
                        warm_ms=0.0,
                        text="",
                        error=f"{type(exc).__name__}: {exc}",
                    )
                )
            finally:
                if model is not None:
                    del model
                cleanup_cuda()
    return results


async def bench_tts(decoder: AudioDecoder, voice: str, runs: int) -> list[TtsBench]:
    cases = [
        ("short(24c)", TTS_SHORT_TEXT),
        ("medium(115c)", TTS_MEDIUM_TEXT),
    ]
    results: list[TtsBench] = []
    for label, text in cases:
        edge_times: list[float] = []
        raw_mp3 = b""
        for _ in range(runs):
            t0 = time.perf_counter()
            raw_mp3 = await synthesize_edge_mp3(text, voice)
            edge_times.append((time.perf_counter() - t0) * 1000.0)
        avg_edge_ms = statistics.mean(edge_times)

        raw_b64_len = len(base64.b64encode(raw_mp3))
        results.append(
            TtsBench(
                label=label,
                variant="edge_raw",
                edge_ms=avg_edge_ms,
                ffmpeg_ms=0.0,
                total_ms=avg_edge_ms,
                mp3_bytes=len(raw_mp3),
                b64_bytes=raw_b64_len,
                ble_est_s=raw_b64_len / 10240.0,
            )
        )

        for variant, bitrate in (("edge_24k", "24k"), ("edge_16k", "16k")):
            ff_times: list[float] = []
            enc_mp3 = b""
            for _ in range(runs):
                t1 = time.perf_counter()
                enc_mp3 = await decoder.encode_wav_to_mp3(raw_mp3, bitrate=bitrate, input_ext="mp3")
                ff_times.append((time.perf_counter() - t1) * 1000.0)
            avg_ff_ms = statistics.mean(ff_times)
            b64_len = len(base64.b64encode(enc_mp3))
            results.append(
                TtsBench(
                    label=label,
                    variant=variant,
                    edge_ms=avg_edge_ms,
                    ffmpeg_ms=avg_ff_ms,
                    total_ms=avg_edge_ms + avg_ff_ms,
                    mp3_bytes=len(enc_mp3),
                    b64_bytes=b64_len,
                    ble_est_s=b64_len / 10240.0,
                )
            )
    return results


async def bench_muse(socket_path: str, timeout_s: float) -> list[MuseBench]:
    adapter = MuseGadgetAdapter(socket_path=socket_path, timeout_seconds=timeout_s)
    results: list[MuseBench] = []
    for prompt in MUSE_PROMPTS:
        t0 = time.perf_counter()
        first_status_ms: float | None = None
        first_delta_ms: float | None = None
        status_events = 0

        def on_status(update: MuseStatusUpdate) -> None:
            nonlocal first_status_ms, first_delta_ms, status_events
            now_ms = (time.perf_counter() - t0) * 1000.0
            status_events += 1
            if first_status_ms is None:
                first_status_ms = now_ms
            if update.partial_reply and first_delta_ms is None:
                first_delta_ms = now_ms

        try:
            res = await adapter.send_message(prompt, on_status=on_status)
            done_ms = (time.perf_counter() - t0) * 1000.0
            results.append(
                MuseBench(
                    prompt=prompt,
                    first_status_ms=first_status_ms,
                    first_delta_ms=first_delta_ms,
                    done_ms=done_ms,
                    status_events=status_events,
                    reply_chars=len(res.reply_text),
                    reply_preview=res.reply_text.replace("\n", " ")[:60],
                )
            )
        except Exception as exc:
            done_ms = (time.perf_counter() - t0) * 1000.0
            results.append(
                MuseBench(
                    prompt=prompt,
                    first_status_ms=first_status_ms,
                    first_delta_ms=first_delta_ms,
                    done_ms=done_ms,
                    status_events=status_events,
                    reply_chars=0,
                    reply_preview="",
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
    return results


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Benchmark zepp-muse-voice bridge-server pipeline.")
    p.add_argument("--models", default="large-v3-turbo,small", help="Comma-separated Whisper models")
    p.add_argument("--compute-types", default="int8_float32,int8", help="Comma-separated compute types")
    p.add_argument("--device", default="cuda", help="STT device (cuda/cpu)")
    p.add_argument("--language", default="ja", help="STT language")
    p.add_argument("--runs", type=int, default=3, help="Number of STT/decode runs per config")
    p.add_argument("--tts-runs", type=int, default=2, help="Number of TTS runs per case")
    p.add_argument("--voice", default="ja-JP-NanamiNeural", help="edge-tts voice")
    p.add_argument("--socket", default="/run/musegadget/musegadget.sock", help="musegadget socket path")
    p.add_argument("--muse-timeout", type=float, default=90.0, help="Muse timeout seconds")
    p.add_argument("--skip-muse", action="store_true", help="Skip real Muse RTT benchmark")
    return p.parse_args()


def print_summary(
    dec: DecodeBench,
    stt_rows: list[SttBench],
    tts_rows: list[TtsBench],
    muse_rows: list[MuseBench],
) -> None:
    print("\n=== 1. Audio Decode (Opus -> 16kHz mono WAV) ===")
    print(
        f"opus={dec.opus_bytes}B -> wav={dec.wav_bytes}B | "
        f"avg={dec.avg_ms:.1f}ms (min={dec.min_ms:.1f}, max={dec.max_ms:.1f})"
    )

    print("\n=== 2. STT GPU Benchmark ===")
    print(
        f"{'model':<16} {'compute':<13} {'profile':<11} {'load_s':>6} {'vram':>6} "
        f"{'1st_ms':>7} {'warm_ms':>7}  text"
    )
    print("-" * 100)
    for r in stt_rows:
        vram_str = f"{r.vram_mib}" if r.vram_mib is not None else "-"
        if r.error:
            print(
                f"{r.model:<16} {r.compute_type:<13} {r.profile:<11} {'-':>6} {vram_str:>6} "
                f"{'-':>7} {'-':>7}  ERR: {r.error}"
            )
        else:
            print(
                f"{r.model:<16} {r.compute_type:<13} {r.profile:<11} {r.load_s:>6.2f} {vram_str:>6} "
                f"{r.first_ms:>7.1f} {r.warm_ms:>7.1f}  {r.text[:40]}"
            )

    print("\n=== 3. TTS Benchmark (BLE est. @ 10 KB/s base64) ===")
    print(
        f"{'case':<13} {'variant':<9} {'edge_ms':>8} {'ff_ms':>7} {'total_ms':>9} "
        f"{'mp3_B':>7} {'b64_B':>7} {'ble_s':>6}"
    )
    print("-" * 76)
    for t in tts_rows:
        print(
            f"{t.label:<13} {t.variant:<9} {t.edge_ms:>8.1f} {t.ffmpeg_ms:>7.1f} {t.total_ms:>9.1f} "
            f"{t.mp3_bytes:>7} {t.b64_bytes:>7} {t.ble_est_s:>6.2f}"
        )

    if muse_rows:
        print("\n=== 4. Real Muse RTT Benchmark ===")
        print(
            f"{'prompt':<20} {'1st_stat':>9} {'1st_dlt':>9} {'done_ms':>9} {'evs':>4} {'ch':>4}  preview"
        )
        print("-" * 96)
        for m in muse_rows:
            fs = f"{m.first_status_ms:.0f}ms" if m.first_status_ms is not None else "-"
            fd = f"{m.first_delta_ms:.0f}ms" if m.first_delta_ms is not None else "-"
            if m.error:
                print(
                    f"{m.prompt[:20]:<20} {fs:>9} {fd:>9} {m.done_ms:>8.0f}ms "
                    f"{m.status_events:>4} {m.reply_chars:>4}  ERR: {m.error}"
                )
            else:
                print(
                    f"{m.prompt[:20]:<20} {fs:>9} {fd:>9} {m.done_ms:>8.0f}ms "
                    f"{m.status_events:>4} {m.reply_chars:>4}  {m.reply_preview}"
                )

    print("\n=== 5. Baseline E2E Breakdown (Warm STT, Short TTS edge_24k, Avg Poll 750ms) ===")
    base_stt = next(
        (
            r
            for r in stt_rows
            if r.model == "large-v3-turbo" and r.compute_type == "int8_float32" and r.profile == "baseline" and not r.error
        ),
        next((r for r in stt_rows if not r.error), None),
    )
    base_tts = next(
        (t for t in tts_rows if t.label == "short(24c)" and t.variant == "edge_24k"),
        tts_rows[0] if tts_rows else None,
    )
    ok_muse = [m.done_ms for m in muse_rows if not m.error]
    muse_ms = statistics.mean(ok_muse) if ok_muse else 0.0
    stt_ms = base_stt.warm_ms if base_stt else 0.0
    tts_ms = base_tts.total_ms if base_tts else 0.0
    poll_ms = 750.0
    total_ms = dec.avg_ms + stt_ms + muse_ms + tts_ms + poll_ms
    parts = [
        ("decode", dec.avg_ms),
        ("stt(warm)", stt_ms),
        ("muse", muse_ms),
        ("tts(short 24k)", tts_ms),
        ("poll(avg 1.5s/2)", poll_ms),
    ]
    print(f"{'stage':<18} {'ms':>9} {'share':>8}")
    print("-" * 38)
    for name, ms in parts:
        pct = (ms / total_ms * 100.0) if total_ms > 0 else 0.0
        print(f"{name:<18} {ms:>9.1f} {pct:>7.1f}%")
    print("-" * 38)
    print(f"{'TOTAL (server+poll)':<18} {total_ms:>9.1f} {'100.0%':>8}")
    if base_stt:
        print(f"  * Cold STT load overhead: +{base_stt.load_s * 1000.0:.0f} ms (if unloaded after idle)")
    if base_tts:
        print(f"  * BLE reply audio est.:   +{base_tts.ble_est_s * 1000.0:.0f} ms ({base_tts.b64_bytes} base64 B @ 10KB/s)")


async def async_main() -> int:
    args = parse_args()
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    compute_types = [c.strip() for c in args.compute_types.split(",") if c.strip()]
    decoder = AudioDecoder()

    with tempfile.TemporaryDirectory(prefix="zepp_bench_") as tmp_dir:
        tmp = Path(tmp_dir)
        print(f"[INIT] Synthesizing test command audio via edge-tts ({args.voice})...", flush=True)
        cmd_mp3 = await synthesize_edge_mp3(SAMPLE_COMMAND_TEXT, args.voice)
        opus_path = tmp / "sample.opus"
        wav_path = tmp / "sample.wav"
        opus_bytes = convert_to_opus(cmd_mp3, opus_path)

        print(f"[DECODE] Running {args.runs} iterations...", flush=True)
        dec_res = await bench_decode(decoder, opus_bytes, wav_path, max(1, args.runs))

        print(f"[STT] Running models={models} compute_types={compute_types}...", flush=True)
        stt_rows = bench_stt(models, compute_types, args.device, args.language, wav_path, args.runs)

        print(f"[TTS] Running {args.tts_runs} iterations per case...", flush=True)
        tts_rows = await bench_tts(decoder, args.voice, max(1, args.tts_runs))

        muse_rows: list[MuseBench] = []
        if not args.skip_muse:
            print(f"[MUSE] Sending {len(MUSE_PROMPTS)} short prompts to {args.socket}...", flush=True)
            muse_rows = await bench_muse(args.socket, args.muse_timeout)

        print_summary(dec_res, stt_rows, tts_rows, muse_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(async_main()))
