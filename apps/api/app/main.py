import asyncio
from contextlib import asynccontextmanager, suppress
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.v1.router import api_router
from app.api.v1.studio import router as studio_router
from app.core.config import get_settings
from app.core.database import AsyncSessionLocal, engine
from app.core.middleware import (
    RateLimitMiddleware,
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
)
from app.models import Base
from app.services.seed import ensure_structural_seed

settings = get_settings()

logging.basicConfig(
    level=getattr(logging, settings.asrt_log_level.upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
# Avoid logging provider URLs or authorization callback query parameters.
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("asrt.api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Enforce production safety checks BEFORE accepting any traffic
    current_settings = get_settings()
    current_settings.validate_production_readiness()

    logger.info(
        "Starting ASRT Platform API (env=%s, db=%s)",
        current_settings.asrt_env,
        "sqlite-dev-fallback" if current_settings.is_sqlite else "postgresql",
    )

    # Verify database connectivity early with a clear diagnostic error
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
            # SQLite local dev convenience ONLY; production uses Alembic migrations on PostgreSQL
            if current_settings.is_sqlite and not current_settings.is_production:
                await conn.run_sync(Base.metadata.create_all)
    except Exception as exc:
        logger.error("Database startup connectivity check failed: %s", type(exc).__name__)
        raise RuntimeError(
            "Unable to connect to the configured ASRT database. Verify DATABASE_URL and database health."
        ) from exc

    async with AsyncSessionLocal() as session:
        await ensure_structural_seed(session)
    logger.info("ASRT structural CMS seed verified.")
    worker = None
    if current_settings.run_embedded_worker:
        from app.worker import worker_loop

        worker = asyncio.create_task(worker_loop(), name="asrt-scheduler")
    try:
        yield
    finally:
        if worker:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
        await engine.dispose()
        logger.info("ASRT Platform API shut down cleanly.")


app = FastAPI(
    title="ASRT Platform API",
    version="0.2.0",
    description=(
        "REST API powering the ASRT Sim Racing Platform, Owner Control Centre, "
        "Driver & Sim Shepherds directories, Racing Operations, ASRT Pit Stop, "
        "and future ARC Discord Bot / AI service integrations."
    ),
    docs_url="/api/docs" if not settings.is_production else None,
    redoc_url="/api/redoc" if not settings.is_production else None,
    openapi_url="/api/openapi.json" if not settings.is_production else None,
    lifespan=lifespan,
)

# The last middleware added wraps the others, including their error responses.
app.add_middleware(RequestSizeLimitMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
)
app.add_middleware(SecurityHeadersMiddleware)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled %s on %s %s", type(exc).__name__, request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal server error occurred. Please try again later."},
    )


app.include_router(api_router, prefix="/api/v1")
app.include_router(studio_router, prefix="/api/v1")


@app.get("/")
async def root():
    return {
        "name": "ASRT Platform API",
        "version": "0.2.0",
        "health": "/api/v1/health",
    }
