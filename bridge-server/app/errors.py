"""Domain error types mapped cleanly to HTTP responses."""

from __future__ import annotations


class BridgeError(Exception):
    """Structured error raised by bridge-server components."""

    def __init__(self, http_status: int, error_code: str, message: str) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.error_code = error_code
        self.message = message
