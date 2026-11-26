import logging
import time
from collections import defaultdict, deque

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.app.api.endpoints import router as api_router
from backend.app.core.config import BASE_DIR, settings
from backend.app.engine.database import init_db

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("reverse_ai")

# Initialize database schemas
init_db()

app = FastAPI(
    title=settings.PROJECT_NAME,
    description="Autonomous Data Investigation Platform: Discover. Investigate. Prove.",
    version=settings.VERSION,
    docs_url="/docs" if settings.DEBUG or settings.ENV != "production" else None,
    redoc_url=None,
)

# Cross-Origin Resource Sharing (CORS)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

# Lightweight in-memory rate limiter for write/compute and auth API endpoints
_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_AUTH_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_AUTH_LIMITED_PATHS = (f"{settings.API_PREFIX}/auth/login", f"{settings.API_PREFIX}/auth/register")


def _extract_client_ip(request: Request) -> str:
    if settings.TRUSTED_PROXY:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _prune_and_check_bucket(buckets: dict[str, deque[float]], key: str, limit: int, now: float) -> bool:
    if len(buckets) > 1000:
        stale = [k for k, q in buckets.items() if not q or (now - q[-1]) > 60.0]
        for k in stale:
            del buckets[k]
    bucket = buckets[key]
    while bucket and (now - bucket[0]) > 60.0:
        bucket.popleft()
    if len(bucket) >= limit:
        return False
    bucket.append(now)
    return True


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith(settings.API_PREFIX) and request.method in ("POST", "PATCH", "DELETE"):
        client_ip = _extract_client_ip(request)
        now = time.monotonic()
        if path in _AUTH_LIMITED_PATHS:
            if not _prune_and_check_bucket(_AUTH_RATE_BUCKETS, client_ip, settings.AUTH_RATE_LIMIT_PER_MIN, now):
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Too many authentication attempts. Please retry in a minute."},
                )
        elif not _prune_and_check_bucket(_RATE_BUCKETS, client_ip, settings.RATE_LIMIT_PER_MIN, now):
            return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded. Please retry shortly."})

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; media-src 'self'; connect-src 'self'; frame-ancestors 'none'"
    )
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if path.startswith(settings.API_PREFIX):
        response.headers["Cache-Control"] = "no-store"
    return response


# Global safe exception handler
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception on {request.method} {request.url.path}: {str(exc)}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={
            "error": "InternalServerError",
            "message": "An unexpected error occurred during investigation execution.",
            "detail": str(exc) if settings.DEBUG else "Internal server error. Check server logs for details.",
        },
    )


# Include API Router
app.include_router(api_router, prefix=settings.API_PREFIX)

# Static frontend distribution serving
DIST_DIR = BASE_DIR.parent / "frontend" / "dist"
if DIST_DIR.exists():
    app.mount("/assets", StaticFiles(directory=DIST_DIR / "assets"), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        # Don't intercept API routes
        if full_path.startswith("api"):
            return JSONResponse(status_code=404, content={"detail": "API endpoint not found"})
        file_path = DIST_DIR / full_path
        if file_path.is_file():
            return FileResponse(file_path)
        return FileResponse(DIST_DIR / "index.html")
else:

    @app.get("/")
    def root():
        return {
            "platform": settings.PROJECT_NAME,
            "tagline": settings.TAGLINE,
            "version": settings.VERSION,
            "status": "operational",
            "endpoints": {"api_docs": "/docs", "health": f"{settings.API_PREFIX}/investigations"},
        }
