from __future__ import annotations

import hashlib
import hmac
import time
from typing import Mapping

from fastapi import Request

from app.core.config import Settings

HMAC_SIGNATURE_HEADER = "X-Signature"


def compute_md5_key(timestamp: str, salt_key: str) -> str:
    """Official SoftAggregator callback key: md5(f'{timestamp}{salt_key}').hexdigest()."""
    return hashlib.md5(f"{timestamp}{salt_key}".encode("utf-8")).hexdigest()


def compute_query_hmac(query_params: Mapping[str, str], salt_key: str) -> str:
    """Compute HMAC-SHA256 hex digest over canonically sorted query parameters."""
    canonical = "&".join(
        f"{k}={query_params[k]}"
        for k in sorted(query_params.keys())
        if k
    )
    return hmac.new(
        salt_key.encode("utf-8"),
        canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _extract_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        first_hop = forwarded.split(",")[0].strip()
        if first_hop:
            return first_hop
    return request.client.host if request.client else ""


def verify_softaggregator_get_callback(
    request: Request,
    timestamp: str,
    key: str,
    settings: Settings,
) -> bool:
    """
    Verify an inbound SoftAggregator GET callback:
    1. Optional IP allowlist check (X-Forwarded-For first hop or client host).
    2. Timestamp replay window check (<= softaggregator_timestamp_tolerance_seconds).
    3. Constant-time md5(timestamp + salt_key) check.
    4. Optional/mandatory X-Signature HMAC-SHA256 verification.
    """
    allowed_ips = settings.softaggregator_allowed_ip_set
    if allowed_ips:
        client_ip = _extract_client_ip(request)
        if client_ip not in allowed_ips:
            return False

    if not timestamp or not key:
        return False

    try:
        ts_int = int(timestamp)
    except ValueError:
        return False

    now_ts = int(time.time())
    if abs(now_ts - ts_int) > settings.softaggregator_timestamp_tolerance_seconds:
        return False

    expected_key = compute_md5_key(timestamp, settings.softaggregator_salt_key)
    if not hmac.compare_digest(key.strip().lower(), expected_key.lower()):
        return False

    hmac_header = request.headers.get(HMAC_SIGNATURE_HEADER)
    if hmac_header is not None or settings.softaggregator_require_hmac_header:
        if not hmac_header:
            return False
        expected_hmac = compute_query_hmac(
            dict(request.query_params),
            settings.softaggregator_salt_key,
        )
        if not hmac.compare_digest(hmac_header.strip().lower(), expected_hmac.lower()):
            return False

    return True
