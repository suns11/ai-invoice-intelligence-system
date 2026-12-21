import time
from collections import defaultdict, deque

from fastapi import Header, HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.config import settings


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """If API_KEY is configured every protected route needs the X-API-Key header."""
    if settings.API_KEY and x_api_key != settings.API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


class SecurityHeadersAndRateLimit(BaseHTTPMiddleware):
    """Small in-memory sliding-window limiter + hardening headers.
    For multi-instance deployments move the limiter to Redis / the API gateway."""

    def __init__(self, app):
        super().__init__(app)
        self.hits: dict[str, deque] = defaultdict(deque)

    async def dispatch(self, request: Request, call_next):
        limit = settings.RATE_LIMIT_PER_MIN
        if limit > 0 and request.method != "OPTIONS":
            ip = request.client.host if request.client else "unknown"
            now = time.time()
            q = self.hits[ip]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= limit:
                return JSONResponse({"detail": "Rate limit exceeded"}, status_code=429)
            q.append(now)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
