"""Adapter connecting to official meta/muse-gadget-sdk Linux `musegadget` daemon.

Prefers direct line-oriented JSON over `/run/musegadget/musegadget.sock` (matches
`musegadget/cli.py` and works cleanly inside Docker with only the socket mounted).
When `on_status` is provided, opens a concurrent `{"op": "subscribe_chat"}` NDJSON
stream to observe live `agent.status` / `task.status` / `delta.text_append` events
while sending the prompt via a second `{"message": ..., "wait": ...}` connection.
Falls back to invoking `musegadget send-user-msg` CLI when no socket is present.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import shutil
import socket
from pathlib import Path
from typing import Any

from ..errors import BridgeError
from .base import (
    MuseAdapter,
    MuseResult,
    MuseStatusUpdate,
    StatusCallback,
    format_activity_label,
)

logger = logging.getLogger(__name__)

_MAX_WAIT_S = 600
_SUBSCRIBE_READY_TIMEOUT_S = 2.0
_MUSE_NAME_TIMEOUT_S = 2.0
_MAX_PARTIAL_CHARS = 4096
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")


def _strip_controls(text: str) -> str:
    return _CONTROL_CHARS_RE.sub("", text)


def _extract_reply_text(raw_stdout: str) -> str:
    """Extract reply text from either JSON or plain-text musegadget output."""
    text = raw_stdout.strip()
    if not text:
        return ""
    if text.startswith("{"):
        try:
            payload = json.loads(text)
            if isinstance(payload, dict):
                for key in ("reply", "response", "text", "message", "content"):
                    val = payload.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
        except json.JSONDecodeError:
            pass
    return text


def _append_partial(partial_buf: list[str], chunk: str, *, replace: bool = False) -> str:
    clean = _strip_controls(chunk)
    if replace:
        partial_buf.clear()
        if clean:
            partial_buf.append(clean[:_MAX_PARTIAL_CHARS])
    elif clean:
        current_len = sum(len(part) for part in partial_buf)
        remaining = _MAX_PARTIAL_CHARS - current_len
        if remaining > 0:
            partial_buf.append(clean[:remaining])
    return "".join(partial_buf)


def parse_chat_event(event: dict[str, Any], partial_buf: list[str]) -> MuseStatusUpdate | None:
    """Translate a raw musegadget `chat_event.event` dict into a MuseStatusUpdate."""
    if not isinstance(event, dict) or event.get("type") != "event":
        return None
    payload = event.get("payload")
    if not isinstance(payload, dict):
        return None
    name = event.get("event")

    if name == "agent.status":
        raw_code = payload.get("activity_code")
        code = raw_code.strip().lower() if isinstance(raw_code, str) and raw_code.strip() else None
        raw_text = payload.get("activity_text")
        text = _strip_controls(raw_text).strip() if isinstance(raw_text, str) and raw_text.strip() else None
        if (code is None or code in ("idle", "online")) and not text:
            return None
        label = format_activity_label(code) or "動作中"
        return MuseStatusUpdate(activity_code=code, activity_text=text, status_label=label)

    if name == "task.status":
        raw_status = payload.get("status")
        if not isinstance(raw_status, str) or raw_status.strip().lower() != "running":
            return None
        raw_code = payload.get("activity_code")
        code = raw_code.strip().lower() if isinstance(raw_code, str) and raw_code.strip() else "working"
        raw_text = payload.get("activity_text")
        text = _strip_controls(raw_text).strip() if isinstance(raw_text, str) and raw_text.strip() else None
        label = format_activity_label(code) or "作業中"
        return MuseStatusUpdate(activity_code=code, activity_text=text, status_label=label)

    if name == "delta.text_append":
        chunk = payload.get("text")
        if not isinstance(chunk, str) or not chunk:
            return None
        partial = _append_partial(partial_buf, chunk, replace=False)
        return MuseStatusUpdate(
            activity_code="responding",
            activity_text=None,
            status_label=format_activity_label("responding"),
            partial_reply=partial,
        )

    if name == "message.assistant":
        if payload.get("role") not in (None, "assistant"):
            return None
        text_val = payload.get("display_text")
        if not isinstance(text_val, str) or not text_val.strip():
            text_val = payload.get("content")
        if not isinstance(text_val, str) or not text_val.strip():
            return None
        partial = _append_partial(partial_buf, text_val, replace=True)
        return MuseStatusUpdate(
            activity_code="responding",
            activity_text=None,
            status_label=format_activity_label("responding"),
            partial_reply=partial,
        )

    return None


async def _consume_subscribe_stream(
    reader: asyncio.StreamReader,
    ready_event: asyncio.Event,
    on_status: StatusCallback,
    session_id: str | None = None,
) -> None:
    """Read NDJSON lines from a `subscribe_chat` stream and forward status updates."""
    partial_buf: list[str] = []
    while True:
        raw_line = await reader.readline()
        if not raw_line:
            return
        try:
            record = json.loads(raw_line.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        rec_type = record.get("type")
        if rec_type == "ready":
            ready_event.set()
            continue
        if rec_type == "error":
            logger.debug("musegadget subscribe_chat error: %s", record.get("error"))
            return
        if rec_type == "chat_event":
            event = record.get("event")
            if session_id and isinstance(event, dict):
                payload = event.get("payload")
                ev_session = (
                    (payload.get("session_id") if isinstance(payload, dict) else None)
                    or event.get("session_id")
                )
                if ev_session and ev_session != session_id:
                    continue
            if isinstance(event, dict):
                update = parse_chat_event(event, partial_buf)
                if update is not None:
                    try:
                        on_status(update)
                    except Exception:
                        logger.exception("on_status callback failed")


class MuseGadgetAdapter(MuseAdapter):
    """Talks to `musegadget.service` over UNIX socket or CLI subprocess."""

    def __init__(
        self,
        binary: str = "musegadget",
        socket_path: str = "/run/musegadget/musegadget.sock",
        state_dir: str = "/var/lib/musegadget",
        timeout_seconds: float = 300.0,
        cmd_prefix: list[str] | None = None,
    ) -> None:
        self.binary = binary
        self.socket_path = socket_path
        self.state_dir = state_dir
        self.timeout_seconds = timeout_seconds
        self._cmd_prefix = cmd_prefix
        self._cached_muse_name: str | None = None

    def _clamped_wait_seconds(self) -> int:
        return min(_MAX_WAIT_S, max(1, int(self.timeout_seconds)))

    def _build_cmd(self, text: str, session_id: str | None) -> list[str]:
        wait_sec = self._clamped_wait_seconds()
        base = list(self._cmd_prefix) if self._cmd_prefix is not None else [self.binary]
        cmd = [*base, "send-user-msg", text, "--wait", str(wait_sec)]
        if session_id:
            cmd.extend(["--session-id", session_id])
        return cmd

    def _query_muse_name_sync(self) -> str | None:
        af_unix = getattr(socket, "AF_UNIX", None)
        if af_unix is None or not Path(self.socket_path).exists():
            return None
        try:
            with socket.socket(af_unix, socket.SOCK_STREAM) as sock:
                sock.settimeout(_MUSE_NAME_TIMEOUT_S)
                sock.connect(self.socket_path)
                sock.sendall(b'{"op":"muse_name"}\n')
                raw_line = sock.makefile("rb").readline()
        except OSError:
            return None
        if not raw_line:
            return None
        try:
            reply = json.loads(raw_line.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            return None
        if isinstance(reply, dict) and reply.get("ok"):
            name = reply.get("muse_name")
            if isinstance(name, str) and name.strip():
                return _strip_controls(name).strip()
        return None

    async def get_muse_name(self) -> str | None:
        if self._cached_muse_name:
            return self._cached_muse_name
        if (
            self._cmd_prefix is not None
            or not hasattr(socket, "AF_UNIX")
            or not Path(self.socket_path).exists()
        ):
            return None
        name = await asyncio.to_thread(self._query_muse_name_sync)
        if name:
            self._cached_muse_name = name
        return name

    def _send_via_unix_socket_sync(self, text: str, session_id: str | None) -> MuseResult:
        wait_sec = self._clamped_wait_seconds()
        request: dict[str, Any] = {"message": text, "wait": wait_sec}
        if session_id:
            request["session_id"] = session_id

        af_unix = getattr(socket, "AF_UNIX", None)
        if af_unix is None:
            raise BridgeError(503, "MUSE_UNAVAILABLE", "AF_UNIX sockets are not supported on this platform.")

        try:
            with socket.socket(af_unix, socket.SOCK_STREAM) as sock:
                sock.settimeout(wait_sec + 10.0)
                sock.connect(self.socket_path)
                sock.sendall(json.dumps(request, ensure_ascii=False).encode("utf-8") + b"\n")
                raw_line = sock.makefile("rb").readline()
        except TimeoutError as exc:
            raise BridgeError(
                504,
                "MUSE_TIMEOUT",
                f"musegadget socket timed out after {wait_sec}s.",
            ) from exc
        except OSError as exc:
            raise BridgeError(
                503,
                "MUSE_UNAVAILABLE",
                f"Could not reach musegadget socket ({self.socket_path}): {exc}",
            ) from exc

        if not raw_line:
            raise BridgeError(502, "MUSE_ERROR", "musegadget socket closed without a reply.")
        try:
            reply = json.loads(raw_line.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise BridgeError(502, "MUSE_ERROR", f"Invalid JSON from musegadget socket: {exc}") from exc

        if not isinstance(reply, dict) or not reply.get("ok"):
            err = reply.get("error") if isinstance(reply, dict) else reply
            raise BridgeError(502, "MUSE_ERROR", f"musegadget rejected request: {err}")

        reply_text = reply.get("reply")
        if isinstance(reply_text, str) and reply_text.strip():
            return MuseResult(reply_text=reply_text.strip(), session_id=session_id)

        detail = str(reply.get("detail") or "").strip()
        if reply.get("partial") or reply_text is None:
            raise BridgeError(
                504,
                "MUSE_TIMEOUT",
                f"Muse did not finish answering in {wait_sec}s. {detail}".strip(),
            )
        raise BridgeError(502, "MUSE_ERROR", "Muse finished without a text answer.")

    async def _subscribe_loop(
        self,
        session_id: str | None,
        ready_event: asyncio.Event,
        on_status: StatusCallback,
    ) -> None:
        writer: asyncio.StreamWriter | None = None
        try:
            reader, writer = await asyncio.open_unix_connection(self.socket_path)
            sub_req: dict[str, Any] = {"op": "subscribe_chat"}
            if session_id:
                sub_req["session_id"] = session_id
            writer.write(json.dumps(sub_req, ensure_ascii=False).encode("utf-8") + b"\n")
            await asyncio.wait_for(writer.drain(), timeout=_SUBSCRIBE_READY_TIMEOUT_S)
            await _consume_subscribe_stream(reader, ready_event, on_status, session_id=session_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("musegadget subscribe_chat unavailable: %s", exc)
        finally:
            if writer is not None:
                writer.close()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(writer.wait_closed(), timeout=1.0)

    async def _send_via_unix_socket(
        self,
        text: str,
        session_id: str | None,
        on_status: StatusCallback | None = None,
    ) -> MuseResult:
        wait_sec = self._clamped_wait_seconds()
        sub_task: asyncio.Task[None] | None = None
        if on_status is not None and hasattr(asyncio, "open_unix_connection"):
            ready_event = asyncio.Event()
            sub_task = asyncio.create_task(self._subscribe_loop(session_id, ready_event, on_status))
            ready_wait = asyncio.create_task(ready_event.wait())
            try:
                done, _ = await asyncio.wait(
                    {ready_wait, sub_task},
                    timeout=_SUBSCRIBE_READY_TIMEOUT_S,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if ready_wait not in done and not sub_task.done():
                    logger.debug("musegadget subscribe_chat ready timed out; proceeding without live status")
            finally:
                if not ready_wait.done():
                    ready_wait.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await ready_wait

        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._send_via_unix_socket_sync, text, session_id),
                timeout=wait_sec + 12.0,
            )
        except asyncio.TimeoutError as exc:
            raise BridgeError(
                504,
                "MUSE_TIMEOUT",
                f"musegadget socket timed out after {wait_sec}s.",
            ) from exc
        finally:
            if sub_task is not None and not sub_task.done():
                sub_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await sub_task

    async def send_message(
        self,
        text: str,
        session_id: str | None = None,
        on_status: StatusCallback | None = None,
    ) -> MuseResult:
        if (
            self._cmd_prefix is None
            and hasattr(socket, "AF_UNIX")
            and Path(self.socket_path).exists()
        ):
            return await self._send_via_unix_socket(text, session_id, on_status=on_status)

        if self._cmd_prefix is None and shutil.which(self.binary) is None:
            raise BridgeError(
                503,
                "MUSE_UNAVAILABLE",
                f"musegadget socket ({self.socket_path}) and CLI ({self.binary!r}) not found. "
                "Mount /run/musegadget or set MUSE_BACKEND=mock.",
            )

        cmd = self._build_cmd(text, session_id)
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise BridgeError(503, "MUSE_UNAVAILABLE", f"musegadget executable not found: {self.binary!r}.") from exc

        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=self.timeout_seconds + 2.0)
        except asyncio.TimeoutError as exc:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            raise BridgeError(
                504,
                "MUSE_TIMEOUT",
                f"musegadget timed out after {self.timeout_seconds:.1f}s.",
            ) from exc

        if proc.returncode != 0:
            detail = stderr.decode("utf-8", errors="replace").strip()[:300]
            raise BridgeError(
                502,
                "MUSE_ERROR",
                f"musegadget failed (exit {proc.returncode}): {detail or 'unknown error'}",
            )

        reply = _extract_reply_text(stdout.decode("utf-8", errors="replace"))
        if not reply:
            raise BridgeError(502, "MUSE_ERROR", "musegadget returned an empty response.")
        return MuseResult(reply_text=reply, session_id=session_id)

    def status(self) -> dict[str, Any]:
        sock_ok = Path(self.socket_path).exists()
        bin_ok = self._cmd_prefix is not None or (shutil.which(self.binary) is not None)
        return {
            "backend": "musegadget",
            "ready": sock_ok or bin_ok,
            "socket_present": sock_ok,
        }
