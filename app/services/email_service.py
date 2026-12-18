from __future__ import annotations

import logging
from typing import Literal

from fastapi import HTTPException, status
import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)


async def send_email(
    *,
    to_email: str,
    subject: str,
    html: str,
    text: str | None = None,
) -> bool:
    """
    Deliver a transactional email via Resend.com REST API.

    Returns True when Resend accepted the message, or False in non-production
    environments when RESEND_API_KEY is unset (dev/test fallback).
    Raises HTTP 503 in production if RESEND_API_KEY is missing, or HTTP 502 on
    upstream Resend delivery failure.
    """
    settings = get_settings()
    api_key = settings.resend_api_key

    if not api_key:
        if settings.app_env == "production":
            logger.error("RESEND_API_KEY is not configured in production.")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Email delivery service is not configured. Please contact support.",
            )
        logger.info(
            "RESEND_API_KEY unset in %s mode; skipping external email send to %s",
            settings.app_env,
            to_email,
        )
        return False

    endpoint = f"{settings.resend_api_base_url.rstrip('/')}/emails"
    payload: dict[str, object] = {
        "from": settings.resend_from_email,
        "to": [to_email],
        "subject": subject,
        "html": html,
    }
    if text:
        payload["text"] = text

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                endpoint,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
    except httpx.HTTPError as exc:
        logger.exception("Resend API request failed for %s: %s", to_email, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to send verification email right now. Please try again shortly.",
        ) from exc

    if response.status_code < 200 or response.status_code >= 300:
        logger.error(
            "Resend API returned status %s for %s: %s",
            response.status_code,
            to_email,
            response.text[:300],
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Email delivery failed. Please verify your email address and try again.",
        )

    return True


def _build_otp_html(
    *,
    code: str,
    title: str,
    subtitle: str,
    expires_minutes: int,
) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title}</title>
</head>
<body style="margin:0;padding:0;background-color:#041c13;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#ecfdf5;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="padding:32px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:480px;background-color:#072a1d;border:1px solid #134e37;border-radius:16px;overflow:hidden;">
          <tr>
            <td style="padding:24px 28px;background:linear-gradient(135deg,#063826,#0c5438);border-bottom:1px solid #1a6b4b;text-align:center;">
              <div style="font-size:24px;font-weight:800;letter-spacing:2px;color:#fbbf24;">BN911</div>
              <div style="margin-top:4px;font-size:12px;color:#a7f3d0;letter-spacing:0.6px;text-transform:uppercase;">Account Security</div>
            </td>
          </tr>
          <tr>
            <td style="padding:28px;">
              <h1 style="margin:0 0 10px 0;font-size:20px;font-weight:700;color:#ffffff;">{title}</h1>
              <p style="margin:0 0 22px 0;font-size:14px;line-height:1.6;color:#d1fae5;">{subtitle}</p>
              <div style="background-color:#031810;border:1px solid #fbbf24;border-radius:12px;padding:18px;text-align:center;margin-bottom:22px;">
                <span style="font-size:32px;font-weight:800;letter-spacing:8px;color:#fbbf24;font-family:'Courier New',monospace;">{code}</span>
              </div>
              <p style="margin:0 0 12px 0;font-size:13px;line-height:1.5;color:#a7f3d0;">
                This code expires in <strong>{expires_minutes} minutes</strong> and can only be used once.
              </p>
              <p style="margin:0;font-size:12px;line-height:1.5;color:#6ee7b7;">
                Never share this verification code with anyone, including BN911 staff. If you did not request this code, you can safely ignore this email.
              </p>
            </td>
          </tr>
          <tr>
            <td style="padding:16px 28px;background-color:#041c13;border-top:1px solid #113d2c;text-align:center;font-size:11px;color:#6ee7b7;">
              &copy; BN911 Entertainment &bull; 18+ Responsible Gaming
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


async def send_otp_email(
    to_email: str,
    code: str,
    *,
    purpose: Literal["email_verify", "forgot_password"],
    expires_minutes: int = 5,
) -> bool:
    """Send a BN911-branded 6-digit OTP email via Resend.com."""
    if purpose == "forgot_password":
        subject = f"{code} is your BN911 password reset code"
        title = "Reset your BN911 password"
        subtitle = (
            "We received a request to reset your BN911 login password. "
            "Enter the 6-digit verification code below to continue."
        )
    else:
        subject = f"{code} is your BN911 email verification code"
        title = "Verify your email address"
        subtitle = (
            "Use the 6-digit verification code below in the BN911 Security Center "
            "to confirm and protect your email address."
        )

    html = _build_otp_html(
        code=code,
        title=title,
        subtitle=subtitle,
        expires_minutes=expires_minutes,
    )
    text = (
        f"BN911 Security\n\n"
        f"{title}\n"
        f"Your 6-digit verification code is: {code}\n"
        f"This code expires in {expires_minutes} minutes.\n"
        f"If you did not request this code, please ignore this email."
    )
    return await send_email(
        to_email=to_email,
        subject=subject,
        html=html,
        text=text,
    )
