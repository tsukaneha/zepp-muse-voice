#!/usr/bin/env python3
"""Standalone GPU smoke test for faster-whisper (CUDA compatibility & corruption checks)."""

from __future__ import annotations

import argparse
import gc
import math
import os
import re
import struct
import sys
import tempfile
import time
import wave
from dataclasses import dataclass
from typing import List, Optional


REPEATED_CHAR_RE = re.compile(r"(.)\1{11,}")
REPEATED_NGRAM_RE = re.compile(r"(.{2,6}?)\1{7,}")
NAN_TOKEN_RE = re.compile(r"\bnan\b", re.IGNORECASE)


@dataclass
class SmokeResult:
    compute_type: str
    status: str
    load_s: float
    transcribe_s: float
    chars: int
    reason: str
    text: str = ""


def synthesize_smoke_wav(path: str, sample_rate: int = 16000) -> None:
    """Create a 2.0s 16kHz mono WAV (0.5s silence + 1.0s 440Hz tone + 0.5s silence)."""
    total_samples = sample_rate * 2
    tone_start = int(sample_rate * 0.5)
    tone_end = int(sample_rate * 1.5)
    amplitude = 8000

    frames = bytearray()
    for i in range(total_samples):
        if tone_start <= i < tone_end:
            sample = int(amplitude * math.sin(2.0 * math.pi * 440.0 * (i / sample_rate)))
        else:
            sample = 0
        frames.extend(struct.pack("<h", sample))

    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))


def check_corruption(text: str) -> Optional[str]:
    """Return a failure reason if text shows NaN/corruption heuristics, else None."""
    if "\ufffd" in text:
        return "replacement_char_U+FFFD"
    if NAN_TOKEN_RE.search(text):
        return "nan_token_detected"
    if REPEATED_CHAR_RE.search(text):
        return "extreme_repeated_char"
    if REPEATED_NGRAM_RE.search(text):
        return "extreme_repeated_ngram"
    return None


def cleanup_cuda() -> None:
    gc.collect()
    torch_mod = sys.modules.get("torch")
    if torch_mod is not None:
        cuda_mod = getattr(torch_mod, "cuda", None)
        if cuda_mod is not None and cuda_mod.is_available():
            cuda_mod.empty_cache()


def run_one(
    model_name: str,
    compute_type: str,
    device: str,
    language: str,
    wav_path: str,
) -> SmokeResult:
    from faster_whisper import WhisperModel

    if compute_type.strip().lower() == "float16":
        print(
            "[WARN] compute_type='float16' can emit NaN or corrupted transcripts on some GPUs "
            "(e.g. non-Tensor-Core Turing / GTX 16 series); prefer int8_float32 or int8.",
            file=sys.stderr,
        )

    model = None
    try:
        t0 = time.perf_counter()
        model = WhisperModel(model_name, device=device, compute_type=compute_type)
        load_s = time.perf_counter() - t0

        t1 = time.perf_counter()
        segments, _info = model.transcribe(wav_path, language=language, vad_filter=True)
        text = "".join(seg.text for seg in segments).strip()
        transcribe_s = time.perf_counter() - t1

        bad_reason = check_corruption(text)
        if bad_reason:
            return SmokeResult(
                compute_type=compute_type,
                status="FAIL",
                load_s=load_s,
                transcribe_s=transcribe_s,
                chars=len(text),
                reason=bad_reason,
                text=text,
            )

        return SmokeResult(
            compute_type=compute_type,
            status="PASS",
            load_s=load_s,
            transcribe_s=transcribe_s,
            chars=len(text),
            reason="ok",
            text=text,
        )
    except Exception as exc:  # noqa: BLE001
        return SmokeResult(
            compute_type=compute_type,
            status="FAIL",
            load_s=0.0,
            transcribe_s=0.0,
            chars=0,
            reason=f"{type(exc).__name__}: {exc}",
        )
    finally:
        if model is not None:
            del model
        cleanup_cuda()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Smoke-test faster-whisper GPU model load and inference."
    )
    parser.add_argument("--model", default="large-v3-turbo", help="Whisper model name or path")
    parser.add_argument(
        "--compute-types",
        default="int8_float32,int8",
        help="Comma-separated CTranslate2 compute types to test",
    )
    parser.add_argument("--device", default="cuda", help="Target device (cuda, cpu, auto)")
    parser.add_argument("--language", default="ja", help="Language code for transcribe()")
    parser.add_argument(
        "--wav",
        default=None,
        help="Optional WAV file path; synthesizes a 2.0s 16kHz mono test WAV if omitted",
    )
    return parser.parse_args()


def print_table(results: List[SmokeResult]) -> None:
    print(f"{'compute_type':<14} {'status':<6} {'load_s':>8} {'infer_s':>8} {'chars':>6}  detail")
    print("-" * 68)
    for r in results:
        print(
            f"{r.compute_type:<14} {r.status:<6} {r.load_s:>8.2f} {r.transcribe_s:>8.2f} "
            f"{r.chars:>6}  {r.reason}"
        )
        if r.text:
            preview = r.text.replace("\n", " ")[:120]
            print(f"  [text] {preview}")


def main() -> int:
    args = parse_args()
    compute_types = [ct.strip() for ct in args.compute_types.split(",") if ct.strip()]
    if not compute_types:
        print("No compute types specified.", file=sys.stderr)
        return 1

    temp_dir_obj = None
    wav_path = args.wav
    try:
        if not wav_path:
            temp_dir_obj = tempfile.TemporaryDirectory(prefix="stt_smoke_")
            wav_path = os.path.join(temp_dir_obj.name, "smoke_2s_16k.wav")
            synthesize_smoke_wav(wav_path)

        results = [
            run_one(
                model_name=args.model,
                compute_type=ct,
                device=args.device,
                language=args.language,
                wav_path=wav_path,
            )
            for ct in compute_types
        ]
    finally:
        if temp_dir_obj is not None:
            temp_dir_obj.cleanup()

    print_table(results)
    return 0 if all(r.status == "PASS" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
