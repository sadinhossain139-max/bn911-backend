from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_token_payload, get_current_user, get_redis
from app.core.database import get_db
from app.core.redis import RedisClient
from app.models import User
from app.schemas.auth import (
    AuthResponse,
    CaptchaResponse,
    ForgotPasswordResetRequest,
    ForgotPasswordResetResponse,
    ForgotPasswordSendRequest,
    ForgotPasswordSendResponse,
    ForgotPasswordVerifyRequest,
    ForgotPasswordVerifyResponse,
    GoogleAuthRequest,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    UserProfileResponse,
)
from app.services.auth_service import (
    build_user_profile,
    forgot_password_reset,
    forgot_password_send,
    forgot_password_verify,
    google_login_user,
    login_user,
    logout_session,
    refresh_session,
    register_user,
)
from app.services.captcha_service import create_captcha_challenge

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get(
    "/captcha",
    response_model=CaptchaResponse,
    status_code=status.HTTP_200_OK,
)
async def get_captcha(
    response: Response,
    redis: RedisClient = Depends(get_redis),
) -> CaptchaResponse:
    response.headers["Cache-Control"] = "no-store"
    return await create_captcha_challenge(redis)


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    payload: RegisterRequest,
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> AuthResponse:
    return await register_user(db, redis, payload)


@router.post("/login", response_model=AuthResponse, status_code=status.HTTP_200_OK)
async def login(
    payload: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> AuthResponse:
    client_ip = request.client.host if request.client else "unknown"
    return await login_user(db, redis, payload, client_ip)


@router.post("/google", response_model=AuthResponse, status_code=status.HTTP_200_OK)
async def google_login(
    payload: GoogleAuthRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    return await google_login_user(db, payload)


@router.post(
    "/forgot-password/send",
    response_model=ForgotPasswordSendResponse,
    status_code=status.HTTP_200_OK,
)
async def request_password_reset_otp(
    payload: ForgotPasswordSendRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> ForgotPasswordSendResponse:
    client_ip = request.client.host if request.client else "unknown"
    return await forgot_password_send(db, redis, payload, client_ip)


@router.post(
    "/forgot-password/verify",
    response_model=ForgotPasswordVerifyResponse,
    status_code=status.HTTP_200_OK,
)
async def verify_password_reset_otp(
    payload: ForgotPasswordVerifyRequest,
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> ForgotPasswordVerifyResponse:
    return await forgot_password_verify(db, redis, payload)


@router.post(
    "/forgot-password/reset",
    response_model=ForgotPasswordResetResponse,
    status_code=status.HTTP_200_OK,
)
async def complete_password_reset(
    payload: ForgotPasswordResetRequest,
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> ForgotPasswordResetResponse:
    return await forgot_password_reset(db, redis, payload)


@router.post(
    "/refresh",
    response_model=AuthResponse,
    status_code=status.HTTP_200_OK,
)
async def refresh(
    payload: RefreshRequest,
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> AuthResponse:
    return await refresh_session(db, redis, payload.refresh_token)


@router.post("/logout", status_code=status.HTTP_200_OK)
async def logout(
    payload: LogoutRequest | None = None,
    token_payload: dict[str, Any] = Depends(get_current_token_payload),
    redis: RedisClient = Depends(get_redis),
) -> dict[str, str]:
    await logout_session(
        redis,
        access_payload=token_payload,
        refresh_token=payload.refresh_token if payload else None,
    )
    return {"status": "signed_out"}


@router.get("/me", response_model=UserProfileResponse, status_code=status.HTTP_200_OK)
async def get_me(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserProfileResponse:
    return await build_user_profile(db, current_user)
