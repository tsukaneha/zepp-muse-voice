"""FastAPI bridge server connecting Zepp OS Side Service to STT & Meta Muse."""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hmac
import logging
import time
import uuid
from typing import AsyncIterator

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from .audio import AudioDecoder
from .config import Settings
from .errors import BridgeError
from .formatter import format_for_watch
from .jobs import JobManager, JobRecord
from .muse.base import MuseAdapter, MuseStatusUpdate, normalize_language
from .muse.mock_adapter import MockMuseAdapter
from .muse.musegadget_adapter import MuseGadgetAdapter
from .schemas import (
    CommandResponse,
    HealthResponse,
    JobStatusResponse,
    MuseHealth,
    STTHealth,
    TTSHealth,
    TextCommandRequest,
    TimingsMs,
    VoiceCommandJsonRequest,
)
from .stt.base import STTAdapter
from .stt.faster_whisper_adapter import FasterWhisperAdapter
from .stt.manager import STTManager
from .stt.mock_adapter import MockSTTAdapter
from .tts.adapters import (
    DisabledTTSAdapter,
    EdgeTTSAdapter,
    MockTTSAdapter,
    PiperTTSAdapter,
    VoicevoxTTSAdapter,
)
from .tts.base import TTSAdapter
from .tts.service import TTSService

logger = logging.getLogger(__name__)


def _configure_app_logging() -> None:
    app_logger = logging.getLogger("app")
    app_logger.setLevel(logging.INFO)
    if not app_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s: %(message)s"))
        app_logger.addHandler(handler)
        app_logger.propagate = False


_configure_app_logging()


def _build_stt_adapter(settings: Settings) -> STTAdapter:
    if settings.stt_backend == "mock":
        return MockSTTAdapter(language=settings.stt_language)
    return FasterWhisperAdapter(
        model_size=settings.stt_model_size,
        language=settings.stt_language,
        compute_type=settings.stt_compute_type,
        device=settings.stt_device,
        fallback_to_cpu=settings.stt_fallback_to_cpu,
        vad_filter=settings.stt_vad_filter,
        vad_min_silence_ms=settings.stt_vad_min_silence_ms,
        beam_size=settings.stt_beam_size,
        without_timestamps=settings.stt_without_timestamps,
        condition_on_previous_text=settings.stt_condition_on_previous_text,
        allow_unsafe_float16=settings.stt_allow_unsafe_float16,
    )


def _build_muse_adapter(settings: Settings) -> MuseAdapter:
    if settings.muse_backend == "mock":
        return MockMuseAdapter()
    return MuseGadgetAdapter(
        binary=settings.musegadget_bin,
        socket_path=settings.musegadget_socket,
        state_dir=settings.musegadget_state_dir,
        timeout_seconds=settings.muse_timeout_seconds,
    )


def _build_tts_adapter(settings: Settings, audio_decoder: AudioDecoder) -> TTSAdapter:
    if not settings.tts_enabled or settings.tts_backend == "disabled":
        return DisabledTTSAdapter()
    if settings.tts_backend == "mock":
        return MockTTSAdapter()
    if settings.tts_backend == "piper":
        return PiperTTSAdapter(
            audio_decoder=audio_decoder,
            binary=settings.tts_piper_bin,
            model_path=settings.tts_piper_model,
            bitrate=settings.tts_mp3_bitrate,
            timeout_seconds=settings.tts_timeout_seconds,
        )
    if settings.tts_backend == "voicevox":
        return VoicevoxTTSAdapter(
            audio_decoder=audio_decoder,
            base_url=settings.tts_voicevox_url,
            speaker=settings.tts_voicevox_speaker,
            bitrate=settings.tts_mp3_bitrate,
            timeout_seconds=settings.tts_timeout_seconds,
        )
    return EdgeTTSAdapter(
        voice=settings.tts_edge_voice,
        voice_en=settings.tts_edge_voice_en,
        audio_decoder=audio_decoder,
        bitrate=settings.tts_mp3_bitrate,
    )


def _make_request_id() -> str:
    return f"req_{uuid.uuid4().hex[:12]}"


def _verify_bearer_token(settings: Settings):
    async def dependency(authorization: str | None = Header(default=None)) -> None:
        if not settings.auth_token:
            if settings.allow_unauthenticated:
                return
            raise BridgeError(
                503,
                "SERVER_ERROR",
                "BRIDGE_AUTH_TOKEN is not configured (set ALLOW_UNAUTHENTICATED=true for local tests only).",
            )
        if not authorization or not authorization.startswith("Bearer "):
            raise BridgeError(401, "AUTH_FAILED", "Missing or malformed Authorization Bearer token.")
        provided = authorization[7:].strip()
        if not hmac.compare_digest(provided, settings.auth_token):
            raise BridgeError(401, "AUTH_FAILED", "Invalid Bearer token.")

    return dependency


async def _parse_voice_request(
    request: Request,
) -> tuple[bytes, str, str | None, str | None, bool | None]:
    """Parse JSON (base64) or multipart/form-data voice command payloads."""
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        try:
            raw_json = await request.json()
            req_obj = VoiceCommandJsonRequest.model_validate(raw_json)
        except (ValueError, ValidationError) as exc:
            raise BridgeError(400, "INVALID_REQUEST", f"Invalid JSON payload: {exc}") from exc
        try:
            audio_bytes = base64.b64decode(req_obj.audio_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise BridgeError(400, "INVALID_AUDIO", f"Invalid base64 audio payload: {exc}") from exc
        return audio_bytes, req_obj.format, req_obj.session_id, req_obj.language, req_obj.tts

    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise BridgeError(400, "INVALID_AUDIO", "Missing 'file' field in multipart upload.")
        audio_bytes = await upload.read()
        filename = getattr(upload, "filename", None) or "voice_cmd.opus"
        input_format = filename.rsplit(".", 1)[-1] if "." in filename else "opus"
        raw_session = form.get("session_id")
        raw_lang = form.get("language")
        raw_tts = form.get("tts")
        session_id = str(raw_session).strip() if raw_session else None
        language = str(raw_lang).strip() if raw_lang else None
        tts_requested: bool | None = None
        if raw_tts is not None:
            tts_requested = str(raw_tts).strip().lower() in ("1", "true", "yes", "on")
        return audio_bytes, input_format, session_id, language, tts_requested

    raise BridgeError(
        400,
        "INVALID_REQUEST",
        "Expected Content-Type 'application/json' or 'multipart/form-data'.",
    )


def create_app(
    settings: Settings | None = None,
    stt_adapter: STTAdapter | None = None,
    muse_adapter: MuseAdapter | None = None,
    audio_decoder: AudioDecoder | None = None,
    tts_adapter: TTSAdapter | None = None,
) -> FastAPI:
    cfg = settings or Settings.from_env()
    decoder = audio_decoder or AudioDecoder(
        ffmpeg_bin=cfg.ffmpeg_bin,
        max_upload_bytes=cfg.max_upload_bytes,
        timeout_seconds=cfg.decode_timeout_seconds,
    )
    stt_mgr = STTManager(
        adapter=stt_adapter or _build_stt_adapter(cfg),
        idle_unload_seconds=cfg.stt_idle_unload_seconds,
        timeout_seconds=cfg.stt_timeout_seconds,
        preload_on_startup=cfg.stt_preload_on_startup,
    )
    muse = muse_adapter or _build_muse_adapter(cfg)
    tts_service = TTSService(
        adapter=tts_adapter or _build_tts_adapter(cfg, decoder),
        enabled=cfg.tts_enabled,
        max_chars=cfg.tts_max_chars,
        max_audio_bytes=cfg.tts_max_audio_bytes,
        timeout_seconds=cfg.tts_timeout_seconds,
    )
    job_mgr = JobManager(ttl_seconds=cfg.job_ttl_seconds)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await stt_mgr.start()
        try:
            yield
        finally:
            await job_mgr.shutdown()
            await stt_mgr.stop()

    app = FastAPI(title="zepp-muse-voice bridge-server", version="0.4.0", lifespan=lifespan)
    app.state.settings = cfg
    app.state.stt_manager = stt_mgr
    app.state.muse = muse
    app.state.audio_decoder = decoder
    app.state.tts_service = tts_service
    app.state.job_manager = job_mgr

    @app.exception_handler(BridgeError)
    async def _bridge_error_handler(request: Request, exc: BridgeError) -> JSONResponse:
        req_id = getattr(request.state, "request_id", _make_request_id())
        logger.warning(
            "BridgeError req=%s status=%s code=%s msg=%s",
            req_id,
            exc.http_status,
            exc.error_code,
            exc.message,
        )
        body = CommandResponse(
            request_id=req_id,
            status="error",
            error_code=exc.error_code,
            error_message=exc.message,
        )
        return JSONResponse(status_code=exc.http_status, content=body.model_dump())

    auth_dep = Depends(_verify_bearer_token(cfg))

    async def _run_muse_job(
        job: JobRecord,
        *,
        session_id: str | None,
        tts_requested: bool | None,
        decode_ms: int,
        stt_ms: int,
        source_label: str,
    ) -> None:
        t_muse = time.monotonic()

        def on_status(update: MuseStatusUpdate) -> None:
            job_mgr.update_status(job.job_id, update)

        try:
            muse_res = await muse.send_message(
                job.transcript,
                session_id=session_id,
                on_status=on_status,
            )
            muse_ms = int((time.monotonic() - t_muse) * 1000)

            formatted = format_for_watch(
                muse_res.reply_text,
                max_chars=cfg.max_display_chars,
                chunk_size=cfg.chunk_size_chars,
            )
            # Expose reply text immediately so the watch can render before TTS completes.
            job.muse_reply = muse_res.reply_text
            job.display_text = formatted.display_text
            job.chunks = formatted.chunks
            job.truncated = formatted.truncated
            job.timings_ms = TimingsMs(
                decode=decode_ms,
                stt=stt_ms,
                muse=muse_ms,
                tts=0,
                total=decode_ms + stt_ms + muse_ms,
            )
            job.stage = "tts"
            job.muse_status_code = "generating"
            job.muse_status_label = "Synthesizing" if job.language == "en" else "音声生成中"
            job.muse_status_text = None
            job.updated_at = time.monotonic()

            tts_out = await tts_service.synthesize_reply(
                formatted.display_text,
                requested=tts_requested,
                language=job.language,
            )
            total_ms = decode_ms + stt_ms + muse_ms + tts_out.elapsed_ms

            job.tts_status = tts_out.status
            job.reply_audio_base64 = tts_out.audio_base64
            job.reply_audio_format = tts_out.audio_format
            job.reply_audio_bytes = tts_out.audio_bytes
            job.tts_error = tts_out.error_message
            job.timings_ms = TimingsMs(
                decode=decode_ms,
                stt=stt_ms,
                muse=muse_ms,
                tts=tts_out.elapsed_ms,
                total=total_ms,
            )
            job.stage = "done"
            job.status = "ok"
            job.muse_status_label = "Done" if job.language == "en" else "完了"
            job.finished_at = time.monotonic()
            job.updated_at = job.finished_at

            logger.info(
                "%s job=%s req=%s reply_chars=%d tts=%s audio_bytes=%d decode_ms=%d stt_ms=%d muse_ms=%d tts_ms=%d total_ms=%d tts_err=%s",
                source_label,
                job.job_id,
                job.request_id,
                len(formatted.display_text),
                tts_out.status,
                tts_out.audio_bytes,
                decode_ms,
                stt_ms,
                muse_ms,
                tts_out.elapsed_ms,
                total_ms,
                tts_out.error_message,
            )
        except asyncio.CancelledError:
            job.stage = "error"
            job.status = "error"
            job.error_code = "SERVER_ERROR"
            job.error_message = "Job cancelled"
            job.finished_at = time.monotonic()
            job.updated_at = job.finished_at
            raise
        except BridgeError as exc:
            job.stage = "error"
            job.status = "error"
            job.error_code = exc.error_code
            job.error_message = exc.message
            job.finished_at = time.monotonic()
            job.updated_at = job.finished_at
            logger.warning(
                "%s-error job=%s req=%s code=%s msg=%s",
                source_label,
                job.job_id,
                job.request_id,
                exc.error_code,
                exc.message,
            )
        except Exception as exc:
            job.stage = "error"
            job.status = "error"
            job.error_code = "SERVER_ERROR"
            job.error_message = f"{type(exc).__name__}: {exc}"
            job.finished_at = time.monotonic()
            job.updated_at = job.finished_at
            logger.exception("%s-crash job=%s req=%s", source_label, job.job_id, job.request_id)

    async def _start_async_job(
        *,
        req_id: str,
        transcript: str,
        language: str,
        session_id: str | None,
        tts_requested: bool | None,
        decode_ms: int,
        stt_ms: int,
        source_label: str,
    ) -> JobStatusResponse:
        muse_name = await muse.get_muse_name()
        job = job_mgr.create_job(
            request_id=req_id,
            transcript=transcript,
            language=language,
            muse_name=muse_name,
            decode_ms=decode_ms,
            stt_ms=stt_ms,
        )
        job.task = asyncio.create_task(
            _run_muse_job(
                job,
                session_id=session_id,
                tts_requested=tts_requested,
                decode_ms=decode_ms,
                stt_ms=stt_ms,
                source_label=source_label,
            )
        )
        return job_mgr.to_response(job)

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            ffmpeg_available=decoder.is_available(),
            stt=STTHealth(**stt_mgr.status()),
            muse=MuseHealth(**muse.status()),
            tts=TTSHealth(**tts_service.status()),
        )

    @app.post("/api/v1/text-command", response_model=CommandResponse, dependencies=[auth_dep])
    async def text_command(request: Request, payload: TextCommandRequest) -> CommandResponse:
        req_id = _make_request_id()
        request.state.request_id = req_id
        t_total_start = time.monotonic()

        text = payload.text.strip()
        if not text:
            raise BridgeError(400, "INVALID_REQUEST", "Text prompt must not be empty.")

        t_muse = time.monotonic()
        muse_res = await muse.send_message(text, session_id=payload.session_id)
        muse_ms = int((time.monotonic() - t_muse) * 1000)

        formatted = format_for_watch(
            muse_res.reply_text,
            max_chars=cfg.max_display_chars,
            chunk_size=cfg.chunk_size_chars,
        )
        lang = normalize_language(payload.language or cfg.stt_language)
        tts_out = await tts_service.synthesize_reply(formatted.display_text, requested=payload.tts, language=lang)
        total_ms = int((time.monotonic() - t_total_start) * 1000)
        logger.info(
            "text-command req=%s reply_chars=%d tts=%s audio_bytes=%d muse_ms=%d tts_ms=%d total_ms=%d tts_err=%s",
            req_id,
            len(formatted.display_text),
            tts_out.status,
            tts_out.audio_bytes,
            muse_ms,
            tts_out.elapsed_ms,
            total_ms,
            tts_out.error_message,
        )
        return CommandResponse(
            request_id=req_id,
            status="ok",
            transcript=text,
            muse_reply=muse_res.reply_text,
            display_text=formatted.display_text,
            chunks=formatted.chunks,
            truncated=formatted.truncated,
            tts_status=tts_out.status,
            reply_audio_base64=tts_out.audio_base64,
            reply_audio_format=tts_out.audio_format,
            reply_audio_bytes=tts_out.audio_bytes,
            tts_error=tts_out.error_message,
            timings_ms=TimingsMs(decode=0, stt=0, muse=muse_ms, tts=tts_out.elapsed_ms, total=total_ms),
        )

    @app.post("/api/v1/text-command/async", response_model=JobStatusResponse, dependencies=[auth_dep])
    async def text_command_async(request: Request, payload: TextCommandRequest) -> JobStatusResponse:
        req_id = _make_request_id()
        request.state.request_id = req_id

        text = payload.text.strip()
        if not text:
            raise BridgeError(400, "INVALID_REQUEST", "Text prompt must not be empty.")

        return await _start_async_job(
            req_id=req_id,
            transcript=text,
            language=normalize_language(payload.language or cfg.stt_language),
            session_id=payload.session_id,
            tts_requested=payload.tts,
            decode_ms=0,
            stt_ms=0,
            source_label="text-command-async",
        )

    @app.post("/api/v1/voice-command", response_model=CommandResponse, dependencies=[auth_dep])
    async def voice_command(request: Request) -> CommandResponse:
        req_id = _make_request_id()
        request.state.request_id = req_id
        t_total_start = time.monotonic()

        audio_bytes, input_format, session_id, language, tts_requested = await _parse_voice_request(request)

        t_decode = time.monotonic()
        async with decoder.decode_to_wav(audio_bytes, input_format=input_format) as wav_path:
            decode_ms = int((time.monotonic() - t_decode) * 1000)

            t_stt = time.monotonic()
            stt_res = await stt_mgr.transcribe(wav_path, language=language)
            stt_ms = int((time.monotonic() - t_stt) * 1000)

        lang = normalize_language(language or cfg.stt_language)
        transcript = stt_res.text.strip()
        if not transcript:
            total_ms = int((time.monotonic() - t_total_start) * 1000)
            empty_msg = "Could not recognize speech." if lang == "en" else "音声を認識できませんでした。"
            return CommandResponse(
                request_id=req_id,
                status="empty_transcript",
                transcript="",
                muse_reply="",
                display_text=empty_msg,
                chunks=[empty_msg],
                truncated=False,
                tts_status="skipped",
                timings_ms=TimingsMs(decode=decode_ms, stt=stt_ms, muse=0, tts=0, total=total_ms),
            )

        t_muse = time.monotonic()
        muse_res = await muse.send_message(transcript, session_id=session_id)
        muse_ms = int((time.monotonic() - t_muse) * 1000)

        formatted = format_for_watch(
            muse_res.reply_text,
            max_chars=cfg.max_display_chars,
            chunk_size=cfg.chunk_size_chars,
        )
        tts_out = await tts_service.synthesize_reply(formatted.display_text, requested=tts_requested, language=lang)
        total_ms = int((time.monotonic() - t_total_start) * 1000)
        logger.info(
            "voice-command req=%s reply_chars=%d tts=%s audio_bytes=%d decode_ms=%d stt_ms=%d muse_ms=%d tts_ms=%d total_ms=%d tts_err=%s",
            req_id,
            len(formatted.display_text),
            tts_out.status,
            tts_out.audio_bytes,
            decode_ms,
            stt_ms,
            muse_ms,
            tts_out.elapsed_ms,
            total_ms,
            tts_out.error_message,
        )
        return CommandResponse(
            request_id=req_id,
            status="ok",
            transcript=transcript,
            muse_reply=muse_res.reply_text,
            display_text=formatted.display_text,
            chunks=formatted.chunks,
            truncated=formatted.truncated,
            tts_status=tts_out.status,
            reply_audio_base64=tts_out.audio_base64,
            reply_audio_format=tts_out.audio_format,
            reply_audio_bytes=tts_out.audio_bytes,
            tts_error=tts_out.error_message,
            timings_ms=TimingsMs(decode=decode_ms, stt=stt_ms, muse=muse_ms, tts=tts_out.elapsed_ms, total=total_ms),
        )

    @app.post("/api/v1/voice-command/async", response_model=JobStatusResponse, dependencies=[auth_dep])
    async def voice_command_async(request: Request) -> JobStatusResponse:
        req_id = _make_request_id()
        request.state.request_id = req_id
        t_total_start = time.monotonic()

        audio_bytes, input_format, session_id, language, tts_requested = await _parse_voice_request(request)

        t_decode = time.monotonic()
        async with decoder.decode_to_wav(audio_bytes, input_format=input_format) as wav_path:
            decode_ms = int((time.monotonic() - t_decode) * 1000)

            t_stt = time.monotonic()
            stt_res = await stt_mgr.transcribe(wav_path, language=language)
            stt_ms = int((time.monotonic() - t_stt) * 1000)

        lang = normalize_language(language or cfg.stt_language)
        transcript = stt_res.text.strip()
        if not transcript:
            total_ms = int((time.monotonic() - t_total_start) * 1000)
            empty_msg = "Could not recognize speech." if lang == "en" else "音声を認識できませんでした。"
            return JobStatusResponse(
                job_id=None,
                request_id=req_id,
                status="empty_transcript",
                stage="done",
                transcript="",
                muse_reply="",
                display_text=empty_msg,
                chunks=[empty_msg],
                truncated=False,
                tts_status="skipped",
                elapsed_ms=total_ms,
                timings_ms=TimingsMs(decode=decode_ms, stt=stt_ms, muse=0, tts=0, total=total_ms),
            )

        return await _start_async_job(
            req_id=req_id,
            transcript=transcript,
            language=lang,
            session_id=session_id,
            tts_requested=tts_requested,
            decode_ms=decode_ms,
            stt_ms=stt_ms,
            source_label="voice-command-async",
        )

    @app.get("/api/v1/jobs/{job_id}", response_model=JobStatusResponse, dependencies=[auth_dep])
    async def get_job_status(request: Request, job_id: str) -> JobStatusResponse:
        request.state.request_id = job_id
        job = job_mgr.get_job(job_id)
        if job is None:
            raise BridgeError(404, "JOB_NOT_FOUND", f"Job not found or expired: {job_id}")
        return job_mgr.to_response(job)

    return app


app = create_app()
