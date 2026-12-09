"""Security utilities: image sanitization, EXIF stripping, headers, and rate limiting."""

from __future__ import annotations

import io
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.middleware.base import BaseHTTPMiddleware

ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}


def sanitize_and_validate_image(
    raw_bytes: bytes, max_bytes: int
) -> tuple[bytes, str]:
    """
    Validate uploaded image via Pillow (not trusting filename/Content-Type),
    enforce size limits, normalize orientation, strip EXIF/GPS metadata, and
    re-encode safely in memory.
    """
    if len(raw_bytes) == 0:
        raise HTTPException(status_code=400, detail="Uploaded image file is empty.")
    if len(raw_bytes) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"Image exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
        )

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            fmt = (img.format or "").upper()
            if fmt not in ALLOWED_IMAGE_FORMATS:
                raise HTTPException(
                    status_code=415,
                    detail="Unsupported image format. Please upload JPEG, PNG, or WEBP.",
                )
            # Apply EXIF orientation before stripping metadata
            clean_img = ImageOps.exif_transpose(img)
            if clean_img.mode not in ("RGB", "L"):
                clean_img = clean_img.convert("RGB")

            # Cap dimensions to 1600px max edge for efficiency
            clean_img.thumbnail((1600, 1600), Image.Resampling.LANCZOS)

            out_buf = io.BytesIO()
            clean_img.save(out_buf, format="JPEG", quality=88, optimize=True)
            return out_buf.getvalue(), "image/jpeg"
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError) as exc:
        raise HTTPException(
            status_code=415,
            detail="Invalid or corrupted image file.",
        ) from exc


class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-IP sliding-window rate limiter."""

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, client_key: str) -> None:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            q = self._hits[client_key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                raise HTTPException(
                    status_code=429,
                    detail="Too many requests. Please wait a minute before trying again.",
                )
            q.append(now)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach strict defensive HTTP security headers to every response."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "img-src 'self' data: blob:; "
            "connect-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'"
        )
        return response
