from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any

from fastapi import HTTPException, status

from app.core.config import get_settings
from app.core.redis import RedisClient


def generate_otp_code() -> str:
    """Generate a cryptographically secure 6-digit numeric OTP."""
    return f"{secrets.randbelow(900000) + 100000}"


def hash_otp_code(code: str) -> str:
    """Hash an OTP code with SHA-256 keyed by JWT secret so plaintext codes are not stored in Redis."""
    settings = get_settings()
    return hmac.new(
        settings.jwt_secret_key.encode("utf-8"),
        code.strip().encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


async def issue_otp(
    redis: RedisClient,
    *,
    otp_key: str,
    cooldown_key: str,
    extra_payload: dict[str, Any] | None = None,
) -> tuple[str, int, int]:
    """
    Enforce resend cooldown, generate and store a hashed 6-digit OTP in Redis.
    Returns (plaintext_code, ttl_seconds, cooldown_seconds).
    """
    settings = get_settings()
    if await redis.get_str(cooldown_key) is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {settings.otp_resend_cooldown_seconds} seconds before requesting another code.",
        )

    code = generate_otp_code()
    record: dict[str, Any] = {
        "codeHash": hash_otp_code(code),
        "attempts": 0,
    }
    if extra_payload:
        record.update(extra_payload)

    await redis.set_json(otp_key, record, ttl_seconds=settings.otp_ttl_seconds)
    await redis.set_str(
        cooldown_key,
        "1",
        ttl_seconds=settings.otp_resend_cooldown_seconds,
    )
    return code, settings.otp_ttl_seconds, settings.otp_resend_cooldown_seconds


async def verify_and_consume_otp(
    redis: RedisClient,
    *,
    otp_key: str,
    cooldown_key: str | None,
    submitted_code: str,
) -> dict[str, Any]:
    """
    Verify a submitted OTP against the hashed Redis record with max-attempt protection.
    Atomically deletes the OTP record on success or when max attempts are exceeded.
    Returns the stored payload dict on success.
    """
    settings = get_settings()
    stored = await redis.get_json(otp_key)
    if not isinstance(stored, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification code has expired or was not found. Please request a new code.",
        )

    expected_hash = stored.get("codeHash")
    legacy_plain = stored.get("code")
    cleaned = submitted_code.strip()

    matched = False
    if isinstance(expected_hash, str):
        matched = hmac.compare_digest(expected_hash, hash_otp_code(cleaned))
    elif isinstance(legacy_plain, str):
        matched = hmac.compare_digest(legacy_plain, cleaned)

    if not matched:
        attempts = int(stored.get("attempts", 0)) + 1
        if attempts >= settings.otp_max_attempts:
            await redis.delete(otp_key)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many incorrect verification attempts. Please request a new code.",
            )
        stored["attempts"] = attempts
        await redis.set_json(otp_key, stored, ttl_seconds=settings.otp_ttl_seconds)
        remaining = settings.otp_max_attempts - attempts
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid verification code. {remaining} attempt(s) remaining.",
        )

    await redis.delete(otp_key)
    if cooldown_key:
        await redis.delete(cooldown_key)
    return stored
