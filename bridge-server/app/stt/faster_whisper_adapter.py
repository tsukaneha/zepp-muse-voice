"""faster-whisper STT adapter with VRAM-safe, broadly compatible GPU/CPU defaults."""

from __future__ import annotations

import gc
import logging
import sys
from pathlib import Path
from typing import Any, Callable

from ..errors import BridgeError
from .base import STTAdapter, STTResult

logger = logging.getLogger(__name__)


def _default_cuda_available() -> bool:
    try:
        import ctranslate2  # type: ignore

        return int(ctranslate2.get_cuda_device_count()) > 0
    except Exception:
        return False


def _default_model_factory(model_size: str, device: str, compute_type: str) -> Any:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError as exc:
        raise BridgeError(
            503,
            "STT_UNAVAILABLE",
            "faster-whisper is not installed. Install requirements-stt.txt or set STT_BACKEND=mock.",
        ) from exc
    return WhisperModel(model_size, device=device, compute_type=compute_type)


class FasterWhisperAdapter(STTAdapter):
    """Lazy-loading faster-whisper adapter with explicit CUDA/CPU error semantics."""

    def __init__(
        self,
        model_size: str = "large-v3-turbo",
        language: str = "ja",
        compute_type: str = "int8_float32",
        device: str = "auto",
        fallback_to_cpu: bool = False,
        vad_filter: bool = True,
        vad_min_silence_ms: int = 500,
        beam_size: int = 1,
        without_timestamps: bool = True,
        condition_on_previous_text: bool = False,
        allow_unsafe_float16: bool = False,
        model_factory: Callable[[str, str, str], Any] | None = None,
        cuda_probe: Callable[[], bool] | None = None,
    ) -> None:
        if compute_type.strip().lower() == "float16" and not allow_unsafe_float16:
            raise ValueError(
                "compute_type='float16' is disabled by default for GPU compatibility; "
                "use 'int8_float32' or 'int8', or set allow_unsafe_float16=True."
            )
        if beam_size < 1:
            raise ValueError("beam_size must be >= 1")
        self.model_size = model_size
        self.language = language
        self.compute_type = compute_type
        self.configured_device = device
        self.fallback_to_cpu = fallback_to_cpu
        self.vad_filter = vad_filter
        self.vad_min_silence_ms = vad_min_silence_ms
        self.beam_size = beam_size
        self.without_timestamps = without_timestamps
        self.condition_on_previous_text = condition_on_previous_text
        self._model_factory = model_factory or _default_model_factory
        self._cuda_probe = cuda_probe or _default_cuda_available
        self._model: Any = None
        self.active_device: str | None = None
        self.active_compute_type: str | None = None

    def is_loaded(self) -> bool:
        return self._model is not None

    def preload_sync(self) -> None:
        self._ensure_loaded()

    def _resolve_initial_device(self) -> str:
        if self.configured_device == "auto":
            return "cuda" if self._cuda_probe() else "cpu"
        return self.configured_device

    def _ensure_loaded(self) -> Any:
        if self._model is not None:
            return self._model

        target_device = self._resolve_initial_device()
        target_compute = self.compute_type
        if target_device == "cpu" and target_compute == "int8_float32":
            # CTranslate2 CPU commonly uses int8
            target_compute = "int8"

        try:
            self._model = self._model_factory(self.model_size, target_device, target_compute)
            self.active_device = target_device
            self.active_compute_type = target_compute
            return self._model
        except BridgeError:
            raise
        except Exception as exc:
            if target_device == "cuda" and self.fallback_to_cpu:
                logger.warning("CUDA STT initialization failed (%s); falling back to CPU (int8).", exc)
                try:
                    self._model = self._model_factory(self.model_size, "cpu", "int8")
                    self.active_device = "cpu"
                    self.active_compute_type = "int8"
                    return self._model
                except Exception as cpu_exc:
                    raise BridgeError(
                        503,
                        "STT_UNAVAILABLE",
                        f"CUDA init failed ({exc}) and CPU fallback failed ({cpu_exc}).",
                    ) from cpu_exc
            if target_device == "cuda":
                raise BridgeError(
                    503,
                    "STT_UNAVAILABLE",
                    f"CUDA STT initialization failed: {exc}. Set STT_FALLBACK_TO_CPU=true to allow CPU fallback.",
                ) from exc
            raise BridgeError(500, "STT_ERROR", f"Failed to load STT model: {exc}") from exc

    def transcribe_sync(self, wav_path: Path, language: str | None = None) -> STTResult:
        model = self._ensure_loaded()
        lang = (language or self.language or "ja").strip()
        try:
            segments, info = model.transcribe(
                str(wav_path),
                language=lang,
                beam_size=self.beam_size,
                without_timestamps=self.without_timestamps,
                condition_on_previous_text=self.condition_on_previous_text,
                vad_filter=self.vad_filter,
                vad_parameters={"min_silence_duration_ms": self.vad_min_silence_ms},
            )
            text = "".join(str(getattr(seg, "text", "")) for seg in segments).strip()
            duration = getattr(info, "duration", None)
            detected_lang = getattr(info, "language", lang) or lang
            return STTResult(text=text, language=str(detected_lang), duration_seconds=duration)
        except BridgeError:
            raise
        except Exception as exc:
            raise BridgeError(500, "STT_ERROR", f"STT transcription failed: {exc}") from exc

    def unload_sync(self) -> None:
        if self._model is not None:
            del self._model
            self._model = None
        self.active_device = None
        self.active_compute_type = None
        gc.collect()
        torch_mod = sys.modules.get("torch")
        if torch_mod is not None:
            cuda = getattr(torch_mod, "cuda", None)
            if cuda is not None and callable(getattr(cuda, "is_available", None)) and cuda.is_available():
                cuda.empty_cache()

    def status(self) -> dict[str, Any]:
        return {
            "backend": "faster_whisper",
            "model_size": self.model_size,
            "compute_type": self.active_compute_type or self.compute_type,
            "configured_device": self.configured_device,
            "active_device": self.active_device,
            "cuda_available": bool(self._cuda_probe()),
        }
