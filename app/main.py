from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1.router import api_v1_router
from app.core.config import get_settings
from app.core.database import AsyncSessionLocal, check_database_health, dispose_database
from app.core.redis import redis_client
from app.core.seed import seed_all
from app.models import Game

logger = logging.getLogger("bn911.backend")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize Redis & probe PostgreSQL gracefully on startup; auto-seed empty DB cleanly."""
    settings = get_settings()
    redis_client.connect()

    db_ok, db_err = await check_database_health()
    redis_ok, redis_mode = await redis_client.ping()
    logger.info(
        "BN911 backend startup (env=%s, db_ok=%s, redis_ok=%s, redis_mode=%s)",
        settings.app_env,
        db_ok,
        redis_ok,
        redis_mode,
    )
    if db_ok:
        try:
            async with AsyncSessionLocal() as session:
                games_count = int(
                    await session.scalar(select(func.count(Game.id))) or 0
                )
                if games_count == 0:
                    seeded = await seed_all(session)
                    logger.info("BN911 auto-seeded empty database: %s", seeded)
        except Exception as exc:
            logger.warning(
                "Skipping startup auto-seed (schema may not be migrated yet): %s",
                exc,
            )
    elif settings.app_env != "production":
        logger.warning("PostgreSQL unreachable during local startup: %s", db_err)

    try:
        yield
    finally:
        await redis_client.close()
        await dispose_database()


def create_app() -> FastAPI:
    settings = get_settings()

    application = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        docs_url="/docs" if settings.app_env != "production" else None,
        redoc_url="/redoc" if settings.app_env != "production" else None,
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": f"HTTP_{exc.status_code}",
                    "message": str(exc.detail),
                }
            },
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Invalid request payload.",
                    "details": jsonable_encoder(exc.errors()),
                }
            },
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(
        _request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception("Unhandled server exception: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "An unexpected server error occurred.",
                }
            },
        )

    @application.get("/health", tags=["system"])
    async def health_check() -> dict[str, Any]:
        db_ok, db_error = await check_database_health()
        redis_ok, redis_detail = await redis_client.ping()

        overall = "ok" if (db_ok and redis_ok) else "degraded"
        return {
            "status": overall,
            "service": settings.app_name,
            "environment": settings.app_env,
            "currency": settings.currency,
            "softaggregator_mode": settings.softaggregator_mode,
            "checks": {
                "database": {
                    "connected": db_ok,
                    "detail": "ok" if db_ok else db_error,
                },
                "redis": {
                    "connected": redis_ok,
                    "detail": redis_detail,
                },
            },
        }

    application.include_router(api_v1_router, prefix="/api/v1")

    return application


app = create_app()
