"""In-memory async job store for non-blocking voice/text commands with live Muse status."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from dataclasses import dataclass, field

from .muse.base import MuseStatusUpdate, format_activity_label, normalize_language
from .schemas import JobStatusResponse, TimingsMs


@dataclass
class JobRecord:
    job_id: str
    request_id: str
    transcript: str
    language: str = "ja"
    status: str = "running"  # running | ok | empty_transcript | error
    stage: str = "muse"  # muse | tts | done | error
    muse_name: str | None = None
    muse_status_code: str | None = None
    muse_status_label: str = "送信中"
    muse_status_text: str | None = None
    partial_reply: str = ""
    muse_reply: str = ""
    display_text: str = ""
    chunks: list[str] = field(default_factory=list)
    truncated: bool = False
    tts_status: str = "disabled"
    reply_audio_base64: str | None = None
    reply_audio_format: str | None = None
    reply_audio_bytes: int = 0
    tts_error: str | None = None
    timings_ms: TimingsMs = field(default_factory=TimingsMs)
    error_code: str | None = None
    error_message: str | None = None
    created_at: float = field(default_factory=time.monotonic)
    updated_at: float = field(default_factory=time.monotonic)
    finished_at: float | None = None
    task: asyncio.Task[None] | None = None


class JobManager:
    """Tracks bounded in-memory background jobs with TTL cleanup."""

    def __init__(self, *, max_jobs: int = 64, ttl_seconds: float = 600.0) -> None:
        self.max_jobs = max(1, max_jobs)
        self.ttl_seconds = max(1.0, ttl_seconds)
        self._jobs: dict[str, JobRecord] = {}

    def prune_expired(self) -> None:
        now = time.monotonic()
        expired = [
            job_id
            for job_id, job in self._jobs.items()
            if job.status != "running" and (now - job.updated_at) >= self.ttl_seconds
        ]
        for job_id in expired:
            self._jobs.pop(job_id, None)

        while len(self._jobs) >= self.max_jobs:
            # Prefer evicting the oldest completed job first; otherwise oldest entry overall.
            completed = [j for j in self._jobs.values() if j.status != "running"]
            victim = min(completed or self._jobs.values(), key=lambda j: j.updated_at)
            if victim.task is not None and not victim.task.done():
                victim.task.cancel()
            self._jobs.pop(victim.job_id, None)

    def create_job(
        self,
        *,
        request_id: str,
        transcript: str,
        language: str = "ja",
        muse_name: str | None = None,
        decode_ms: int = 0,
        stt_ms: int = 0,
    ) -> JobRecord:
        self.prune_expired()
        norm_lang = normalize_language(language)
        job_id = f"job_{uuid.uuid4().hex[:16]}"
        job = JobRecord(
            job_id=job_id,
            request_id=request_id,
            transcript=transcript,
            language=norm_lang,
            muse_name=muse_name,
            muse_status_label="Sending" if norm_lang == "en" else "送信中",
            timings_ms=TimingsMs(decode=decode_ms, stt=stt_ms),
        )
        self._jobs[job_id] = job
        return job

    def get_job(self, job_id: str) -> JobRecord | None:
        self.prune_expired()
        return self._jobs.get(job_id)

    def update_status(self, job_id: str, update: MuseStatusUpdate) -> None:
        job = self._jobs.get(job_id)
        if job is None or job.status != "running":
            return
        if update.activity_code is not None:
            job.muse_status_code = update.activity_code
            localized = format_activity_label(update.activity_code, language=job.language)
            if localized:
                job.muse_status_label = localized
            elif update.status_label:
                job.muse_status_label = update.status_label
        elif update.status_label:
            job.muse_status_label = update.status_label
        if update.activity_text is not None:
            job.muse_status_text = update.activity_text
        elif update.activity_code is not None and update.activity_code != "responding":
            # Clear stale detail text when moving to a new status without detail text.
            job.muse_status_text = None
        if update.partial_reply is not None:
            job.partial_reply = update.partial_reply
        job.updated_at = time.monotonic()

    def to_response(self, job: JobRecord) -> JobStatusResponse:
        ref_end = job.finished_at if job.finished_at is not None else time.monotonic()
        elapsed_ms = max(0, int((ref_end - job.created_at) * 1000))
        return JobStatusResponse(
            job_id=job.job_id,
            request_id=job.request_id,
            status=job.status,
            stage=job.stage,
            muse_name=job.muse_name,
            transcript=job.transcript,
            muse_status_code=job.muse_status_code,
            muse_status_label=job.muse_status_label,
            muse_status_text=job.muse_status_text,
            partial_reply=job.partial_reply,
            elapsed_ms=elapsed_ms,
            muse_reply=job.muse_reply,
            display_text=job.display_text,
            chunks=list(job.chunks),
            truncated=job.truncated,
            tts_status=job.tts_status,
            reply_audio_base64=job.reply_audio_base64,
            reply_audio_format=job.reply_audio_format,
            reply_audio_bytes=job.reply_audio_bytes,
            tts_error=job.tts_error,
            timings_ms=job.timings_ms,
            error_code=job.error_code,
            error_message=job.error_message,
        )

    async def shutdown(self) -> None:
        tasks = [job.task for job in self._jobs.values() if job.task is not None and not job.task.done()]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
