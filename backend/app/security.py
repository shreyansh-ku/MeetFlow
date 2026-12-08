from __future__ import annotations

import os
import re
import threading
import time
from collections import deque
from collections.abc import Iterable
from typing import Any

from fastapi import HTTPException, Request

MAX_TRANSCRIPT_BYTES = 200 * 1024  # 200 KB
DEFAULT_MAX_BODY_BYTES = 256 * 1024  # 256 KB
DEFAULT_ALLOWED_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"

SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"gsk_[A-Za-z0-9_-]{8,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]+"),
    re.compile(r"https://hooks\.slack\.com/services/[^\s\"']+"),
    re.compile(r"ATTA[A-Za-z0-9_-]{12,}"),
    re.compile(r"(?i)(?:key|token)=[^&\s\"']+"),
    re.compile(r"\$2[aby]\$\d{2}\$[./A-Za-z0-9]{20,}"),
)


def redact_secrets(text: str | None, extra_secrets: Iterable[str | None] = ()) -> str:
    """Mask known credential values and common token patterns in text."""
    cleaned = str(text or "")
    for secret in extra_secrets:
        if secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    for pattern in SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def parse_allowed_origins() -> list[str]:
    """Read allowed CORS origins from ALLOWED_ORIGINS, stripping any wildcards."""
    raw = os.getenv("ALLOWED_ORIGINS")
    if raw is None:
        raw = os.getenv("CORS_ALLOWED_ORIGINS")
    if raw is None:
        raw = DEFAULT_ALLOWED_ORIGINS

    origins: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip().rstrip("/")
        if not cleaned or "*" in cleaned:
            continue
        if cleaned not in origins:
            origins.append(cleaned)
    return origins


def is_production_environment() -> bool:
    env = (os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or "").strip().lower()
    return env == "production"


def validate_production_deployment_config() -> None:
    if not is_production_environment():
        return

    missing = [
        name
        for name in ("ALLOWED_ORIGINS", "FRONTEND_URL")
        if not (os.getenv(name) or "").strip()
    ]
    if not parse_allowed_origins():
        missing.append("ALLOWED_ORIGINS")
    if missing:
        names = ", ".join(dict.fromkeys(missing))
        raise RuntimeError(
            "Refusing to start in production without required configuration: "
            f"{names}."
        )


def max_body_bytes_from_env() -> int:
    raw = os.getenv("MAX_BODY_BYTES", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return DEFAULT_MAX_BODY_BYTES


class BodySizeLimitError(Exception):
    pass


class BodySizeLimitMiddleware:
    """Reject HTTP request bodies larger than max_bytes with JSON 413."""

    def __init__(self, app: Any, max_bytes: int | None = None) -> None:
        self.app = app
        self.max_bytes = max_bytes

    def _limit(self) -> int:
        if self.max_bytes is not None:
            return self.max_bytes
        return max_body_bytes_from_env()

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = self._limit()
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        content_length_raw = headers.get(b"content-length")
        if content_length_raw is not None:
            try:
                content_length = int(content_length_raw.decode("ascii"))
            except ValueError:
                await _send_json_error(send, 400, "Invalid Content-Length header.")
                return
            if content_length > limit:
                await _send_json_error(
                    send,
                    413,
                    "Request body exceeds the maximum allowed size.",
                )
                return

        received_bytes = 0

        async def limited_receive() -> dict:
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                chunk = message.get("body", b"")
                received_bytes += len(chunk)
                if received_bytes > limit:
                    raise BodySizeLimitError()
            return message

        response_started = False

        async def guarded_send(message: dict) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except BodySizeLimitError:
            if not response_started:
                await _send_json_error(
                    send,
                    413,
                    "Request body exceeds the maximum allowed size.",
                )


class SecurityHeadersMiddleware:
    """Attach defensive security headers to every HTTP response."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: dict) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {name.lower() for name, _ in headers}
                additions: list[tuple[bytes, bytes]] = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                ]
                if is_production_environment():
                    additions.append(
                        (
                            b"strict-transport-security",
                            b"max-age=63072000; includeSubDomains",
                        )
                    )
                for key, value in additions:
                    if key not in existing:
                        headers.append((key, value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


async def _send_json_error(send: Any, status_code: int, detail: str) -> None:
    body = f'{{"detail":"{detail}"}}'.encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class InMemoryRateLimiter:
    """Simple thread-safe sliding-window rate limiter keyed by (bucket, client_id)."""

    def __init__(self, max_requests: int = 10, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[tuple[str, str], deque[float]] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_environment(cls) -> "InMemoryRateLimiter":
        raw_max = os.getenv("RATE_LIMIT_MAX_REQUESTS", "").strip()
        raw_window = os.getenv("RATE_LIMIT_WINDOW_SECONDS", "").strip()
        max_requests = int(raw_max) if raw_max.isdigit() and int(raw_max) > 0 else 10
        window_seconds = int(raw_window) if raw_window.isdigit() and int(raw_window) > 0 else 60
        return cls(max_requests=max_requests, window_seconds=window_seconds)

    def check(self, bucket: str, client_id: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        key = (bucket, client_id)
        with self._lock:
            entries = self._hits.setdefault(key, deque())
            while entries and entries[0] <= cutoff:
                entries.popleft()
            if len(entries) >= self.max_requests:
                retry_after = max(1, int(entries[0] + self.window_seconds - now) + 1)
                return False, retry_after
            entries.append(now)
            return True, 0


def rate_limit(bucket: str):
    """FastAPI dependency enforcing per-client rate limiting on sensitive endpoints."""

    def dependency(request: Request) -> None:
        limiter: InMemoryRateLimiter | None = getattr(
            request.app.state,
            "rate_limiter",
            None,
        )
        if limiter is None:
            return
        client_id = request.client.host if request.client and request.client.host else "local"
        allowed, retry_after = limiter.check(bucket, client_id)
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Rate limit exceeded. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

    return dependency
