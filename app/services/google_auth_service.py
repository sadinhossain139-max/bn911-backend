from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import HTTPException, status
import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_VALID_GOOGLE_ISSUERS = {
    "accounts.google.com",
    "https://accounts.google.com",
}


async def verify_google_id_token(id_token: str) -> dict[str, Any]:
    """
    Verify a Google Identity Services ID token against Google's tokeninfo endpoint.

    Validates signature (via Google), audience (GOOGLE_CLIENT_ID), issuer, expiry,
    and verified email claim. Returns normalized claims dict:
    {"sub": str, "email": str, "name": str | None, "picture": str | None}.
    """
    settings = get_settings()
    if not settings.google_client_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Sign-In is not configured on the server.",
        )

    token = id_token.strip()
    if not token or len(token) < 20:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google ID token.",
        )

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                settings.google_tokeninfo_url,
                params={"id_token": token},
            )
    except httpx.HTTPError as exc:
        logger.exception("Google tokeninfo verification request failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to verify Google account right now. Please try again.",
        ) from exc

    if response.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google Sign-In token is invalid or expired.",
        )

    claims = response.json()
    if not isinstance(claims, dict):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed Google token payload.",
        )

    aud = str(claims.get("aud") or "")
    if aud != settings.google_client_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google token audience mismatch.",
        )

    iss = str(claims.get("iss") or "")
    if iss and iss not in _VALID_GOOGLE_ISSUERS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google token issuer.",
        )

    exp_raw = claims.get("exp")
    if exp_raw is not None:
        try:
            if int(exp_raw) < int(time.time()):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Google Sign-In token has expired.",
                )
        except ValueError:
            pass

    email_verified = claims.get("email_verified")
    if email_verified not in (True, "true", "True", "1", 1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your Google account email must be verified to sign in.",
        )

    sub = str(claims.get("sub") or "").strip()
    email = str(claims.get("email") or "").strip().lower()
    if not sub or not email or "@" not in email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google account is missing required identity claims.",
        )

    name_raw = claims.get("name")
    name = str(name_raw).strip() if isinstance(name_raw, str) and name_raw.strip() else None
    picture_raw = claims.get("picture")
    picture = str(picture_raw).strip() if isinstance(picture_raw, str) and picture_raw.strip() else None

    return {
        "sub": sub,
        "email": email,
        "name": name,
        "picture": picture,
    }
