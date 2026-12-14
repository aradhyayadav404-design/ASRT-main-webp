from collections import defaultdict, deque
import time

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings


NO_STORE_PREFIXES = (
    "/api/v1/integrations/",
    "/api/v1/email/",
    "/api/v1/public/news",
    "/api/v1/public/racing",
    "/api/v1/auth/",
    "/api/v1/driver/",
    "/api/v1/social/",
    "/api/v1/admin/",
    "/api/v1/cms/",
    "/api/v1/health",
    "/api/v1/public/email/",
    "/api/v1/public/newsletter/",
    "/api/v1/public/home",
    "/api/v1/public/sim-shepherds",
    "/api/v1/public/drivers",
    "/api/v1/public/pit-stop",
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Adds baseline security headers and strict no-store caching on access/visibility endpoints."""

    async def dispatch(self, request: Request, call_next):
        origin = request.headers.get("origin")
        if (request.method in {"POST", "PATCH", "PUT", "DELETE"}
                and origin and origin not in get_settings().cors_origin_list
                and ("asrt_session" in request.cookies or request.url.path == "/api/v1/auth/owner/login")):
            response = JSONResponse({"detail": "Untrusted request origin."}, status_code=403)
        else:
            response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        if request.url.path.startswith(NO_STORE_PREFIXES):
            response.headers["Cache-Control"] = "no-store, private, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers.add_vary_header("Cookie, Authorization")
        return response


class RequestSizeLimitMiddleware:
    """Bounds request buffering even when the client streams without a Content-Length."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope["path"]
        settings = get_settings()
        is_upload = any(
            part in path for part in ("/media", "/avatar", "/portrait", "/homepage-banner/upload", "/upload-logo")
        )
        limit = settings.max_upload_body_bytes if is_upload else settings.max_json_body_bytes

        try:
            length = int(Headers(scope=scope).get("content-length", "0"))
            if length < 0:
                raise ValueError
        except ValueError:
            await JSONResponse({"detail": "Invalid Content-Length header."}, status_code=400)(scope, receive, send)
            return

        if length <= limit:
            body = bytearray()
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                if len(chunk) > limit - len(body):
                    break
                body.extend(chunk)
                if not message.get("more_body", False):
                    buffered: Message | None = {"type": "http.request", "body": bytes(body), "more_body": False}
                    del body

                    async def replay_body() -> Message:
                        nonlocal buffered
                        if buffered is None:
                            return await receive()
                        message, buffered = buffered, None
                        return message

                    await self.app(scope, replay_body, send)
                    return

        await JSONResponse(
            {"detail": f"Request payload exceeds maximum allowed size ({limit} bytes)."},
            status_code=413,
        )(scope, receive, send)


class SlidingWindowRateLimiter:
    """In-memory per-IP sliding window rate limiter (60s window)."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._next_cleanup = 0.0

    def clear(self) -> None:
        self._buckets.clear()
        self._next_cleanup = 0.0

    def check(self, key: str, limit: int, window_seconds: int = 60) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        if now >= self._next_cleanup:
            self._buckets = defaultdict(
                deque, {name: bucket for name, bucket in self._buckets.items() if bucket and bucket[-1] > cutoff}
            )
            self._next_cleanup = now + window_seconds
        bucket = self._buckets[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(window_seconds - (now - bucket[0])))
            return False, retry_after
        bucket.append(now)
        return True, 0


rate_limiter = SlidingWindowRateLimiter()


# Atomic across processes. Redis uses its own clock to avoid worker clock skew.
_WINDOW = """
local t = redis.call('TIME')
local now = t[1]*1000 + math.floor(t[2]/1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now-60000)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[1]) then
    local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
    return math.max(1, math.ceil((oldest[2]+60000-now)/1000))
end
redis.call('ZADD', KEYS[1], now, ARGV[2])
redis.call('PEXPIRE', KEYS[1], 60000)
return 0
"""
_redis = None
_retry_redis_at = 0.0


async def shared_limit(key: str, limit: int) -> tuple[bool, int] | None:
    import asyncio
    import logging
    import secrets

    global _redis, _retry_redis_at
    if time.monotonic() < _retry_redis_at:
        return None
    try:
        if _redis is None:
            from redis.asyncio import Redis

            _redis = Redis.from_url(get_settings().redis_url, socket_connect_timeout=0.3,
                                    socket_timeout=0.3, max_connections=32)
        async with asyncio.timeout(0.5):
            delay = await _redis.eval(_WINDOW, 1, f"asrt:limit:{key}", limit, secrets.token_hex(12))
        return delay == 0, delay
    except Exception:
        _retry_redis_at = time.monotonic() + 15
        logging.getLogger("asrt.api").warning("Shared limiter unavailable, using local limits for 15s")
        return None


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Applies tiered per-IP rate limits on auth, public write, and general API routes."""

    async def dispatch(self, request: Request, call_next):
        settings = get_settings()
        if not settings.rate_limit_enabled:
            return await call_next(request)

        path = request.url.path
        if path in ("/", "/api/v1/health"):
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"

        if path.startswith("/api/v1/auth/owner/login"):
            bucket_name = "auth_login"
            limit = settings.rate_limit_auth_per_minute
        elif request.method in ("POST", "PUT", "PATCH", "DELETE") and path.startswith(
            "/api/v1/public/"
        ):
            bucket_name = "public_write"
            limit = settings.rate_limit_public_write_per_minute
        else:
            bucket_name = "general"
            limit = settings.rate_limit_default_per_minute

        key = f"{bucket_name}:{client_ip}"
        decision = await shared_limit(key, limit) if settings.shared_rate_limit_enabled else None
        allowed, retry_after = decision if decision is not None else rate_limiter.check(key, limit)
        if not allowed:
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": str(retry_after)},
                content={
                    "detail": "Too many requests. Please slow down and try again shortly."
                },
            )
        return await call_next(request)
