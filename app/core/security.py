from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from typing import Any, Literal
import uuid

import bcrypt
from jose import JWTError, jwt

from app.core.config import get_settings

_BD_PHONE_PATTERN = re.compile(r"^(?:\+?880|0)?(1[3-9]\d{8})$")


class TokenError(Exception):
    """Raised when a JWT is invalid, expired, or of an unexpected type."""


def hash_password(plain_password: str) -> str:
    """Hash a UTF-8 password directly via bcrypt (Python 3.12 safe, <= 72 bytes)."""
    raw = plain_password.encode("utf-8")
    if len(raw) > 72:
        raise ValueError("Password must not exceed 72 UTF-8 bytes.")
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(raw, salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    raw = plain_password.encode("utf-8")
    if len(raw) > 72:
        return False
    try:
        return bcrypt.checkpw(raw, password_hash.encode("utf-8"))
    except ValueError:
        return False


def normalize_bd_phone(raw_phone: str) -> str:
    """
    Normalize a Bangladesh mobile number into canonical +8801XXXXXXXXX format.
    Accepts 01[3-9]XXXXXXXX, 1[3-9]XXXXXXXX, 8801[3-9]XXXXXXXX, or +8801[3-9]XXXXXXXX.
    """
    cleaned = re.sub(r"[\s\-()]+", "", raw_phone.strip())
    match = _BD_PHONE_PATTERN.match(cleaned)
    if not match:
        raise ValueError(
            "Enter a valid Bangladesh mobile number (e.g. 01712345678 or +8801712345678)."
        )
    return f"+880{match.group(1)}"


def create_access_token(user_id: str) -> tuple[str, str, int]:
    """Create a signed HS256 JWT access token. Returns (token, jti, expires_in_seconds)."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expires_in = settings.jwt_access_expire_minutes * 60
    jti = str(uuid.uuid4())

    payload: dict[str, Any] = {
        "sub": user_id,
        "jti": jti,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=expires_in)).timestamp()),
    }
    token = jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return token, jti, expires_in


def create_refresh_token(user_id: str) -> tuple[str, str, int]:
    """Create a signed HS256 JWT refresh token. Returns (token, jti, expires_in_seconds)."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expires_in = settings.jwt_refresh_expire_days * 24 * 3600
    jti = str(uuid.uuid4())

    payload: dict[str, Any] = {
        "sub": user_id,
        "jti": jti,
        "type": "refresh",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=expires_in)).timestamp()),
    }
    token = jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return token, jti, expires_in


def decode_token(
    token: str,
    expected_type: Literal["access", "refresh"],
) -> dict[str, Any]:
    """Decode and strictly validate an HS256 JWT access or refresh token."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=["HS256"],
        )
    except JWTError as exc:
        raise TokenError("Invalid or expired token.") from exc

    token_type = payload.get("type")
    sub = payload.get("sub")
    jti = payload.get("jti")
    exp = payload.get("exp")

    if token_type != expected_type:
        raise TokenError(f"Expected a '{expected_type}' token.")
    if not isinstance(sub, str) or not sub:
        raise TokenError("Token missing subject claim.")
    if not isinstance(jti, str) or not jti:
        raise TokenError("Token missing jti claim.")
    if not isinstance(exp, (int, float)):
        raise TokenError("Token missing exp claim.")

    return payload
