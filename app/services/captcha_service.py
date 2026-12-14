from __future__ import annotations

import base64
import hmac
import secrets
import uuid
from xml.sax.saxutils import escape as xml_escape

from app.core.redis import RedisClient, RedisKeys
from app.schemas.auth import CaptchaResponse

CAPTCHA_TTL_SECONDS = 300
CAPTCHA_LENGTH = 4
_CAPTCHA_DIGITS = "23456789"
CAPTCHA_ERROR_MESSAGE_BN = "রোবট ভেরিফিকেশন কোড সঠিক নয়। অনুগ্রহ করে আবার চেষ্টা করুন।"

_RNG = secrets.SystemRandom()
_DIGIT_PALETTE = ("#F8FAFC", "#FDE047", "#38BDF8", "#34D399", "#FB923C")
_NOISE_PALETTE = ("#38BDF8", "#F59E0B", "#94A3B8", "#22D3EE", "#A78BFA")


def generate_captcha_code(length: int = CAPTCHA_LENGTH) -> str:
    """Generate a clean numeric CAPTCHA code avoiding ambiguous 0/1 digits."""
    return "".join(secrets.choice(_CAPTCHA_DIGITS) for _ in range(length))


def render_captcha_svg(code: str) -> str:
    """Render an inline SVG challenge with rotated digits, shuffled DOM nodes, and noise."""
    width = 160
    height = 52

    noise_curves: list[str] = []
    for _ in range(5):
        x1 = _RNG.randint(4, 30)
        y1 = _RNG.randint(8, height - 8)
        cx = _RNG.randint(45, 115)
        cy = _RNG.randint(4, height - 4)
        x2 = _RNG.randint(width - 30, width - 4)
        y2 = _RNG.randint(8, height - 8)
        stroke = _RNG.choice(_NOISE_PALETTE)
        opacity = round(_RNG.uniform(0.24, 0.45), 2)
        stroke_width = round(_RNG.uniform(1.1, 1.9), 2)
        noise_curves.append(
            f'<path d="M {x1} {y1} Q {cx} {cy} {x2} {y2}" '
            f'fill="none" stroke="{stroke}" stroke-width="{stroke_width}" '
            f'stroke-opacity="{opacity}" stroke-linecap="round"/>'
        )

    noise_dots: list[str] = []
    for _ in range(16):
        dx = _RNG.randint(6, width - 6)
        dy = _RNG.randint(6, height - 6)
        r = round(_RNG.uniform(0.9, 1.8), 2)
        fill = _RNG.choice(_NOISE_PALETTE)
        opacity = round(_RNG.uniform(0.25, 0.55), 2)
        noise_dots.append(
            f'<circle cx="{dx}" cy="{dy}" r="{r}" fill="{fill}" fill-opacity="{opacity}"/>'
        )

    digit_nodes: list[str] = []
    spacing = 32
    start_x = 28
    for idx, ch in enumerate(code):
        tx = start_x + idx * spacing + _RNG.randint(-3, 3)
        ty = 34 + _RNG.randint(-4, 4)
        rot = _RNG.randint(-16, 16)
        font_size = _RNG.randint(26, 31)
        color = _RNG.choice(_DIGIT_PALETTE)
        escaped_ch = xml_escape(ch)
        digit_nodes.append(
            f'<text x="0" y="0" text-anchor="middle" '
            f'transform="translate({tx} {ty}) rotate({rot})" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="{font_size}" font-weight="800" fill="{color}" '
            f'letter-spacing="1">{escaped_ch}</text>'
        )
    # Shuffle DOM text nodes while preserving exact visual (x, y) coordinates.
    _RNG.shuffle(digit_nodes)

    crossing_lines: list[str] = []
    for _ in range(2):
        lx1 = _RNG.randint(8, 36)
        ly1 = _RNG.randint(10, height - 10)
        lx2 = _RNG.randint(width - 36, width - 8)
        ly2 = _RNG.randint(10, height - 10)
        stroke = _RNG.choice(_NOISE_PALETTE)
        crossing_lines.append(
            f'<line x1="{lx1}" y1="{ly1}" x2="{lx2}" y2="{ly2}" '
            f'stroke="{stroke}" stroke-width="1.4" stroke-opacity="0.32" '
            f'stroke-linecap="round"/>'
        )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="Verification code">'
        '<defs>'
        '<linearGradient id="bn911-cap-bg" x1="0%" y1="0%" x2="100%" y2="100%">'
        '<stop offset="0%" stop-color="#0B1220"/>'
        '<stop offset="100%" stop-color="#17253B"/>'
        '</linearGradient>'
        '</defs>'
        f'<rect width="{width}" height="{height}" rx="8" fill="url(#bn911-cap-bg)" '
        'stroke="#334155" stroke-width="1"/>'
        f'{"".join(noise_curves)}'
        f'{"".join(noise_dots)}'
        f'{"".join(digit_nodes)}'
        f'{"".join(crossing_lines)}'
        '</svg>'
    )


def svg_to_data_url(svg_markup: str) -> str:
    """Encode an SVG string as a base64 data URI."""
    encoded = base64.b64encode(svg_markup.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


async def create_captcha_challenge(redis: RedisClient) -> CaptchaResponse:
    """Generate a single-use CAPTCHA challenge stored in Redis for 5 minutes."""
    captcha_id = str(uuid.uuid4())
    code = generate_captcha_code()
    await redis.set_str(
        RedisKeys.captcha(captcha_id),
        code,
        ttl_seconds=CAPTCHA_TTL_SECONDS,
    )
    svg_markup = render_captcha_svg(code)
    return CaptchaResponse(
        captcha_id=captcha_id,
        image_data_url=svg_to_data_url(svg_markup),
        expires_in_seconds=CAPTCHA_TTL_SECONDS,
    )


async def verify_and_consume_captcha(
    redis: RedisClient,
    captcha_id: str | None,
    captcha_answer: str | None,
) -> bool:
    """
    Atomically read and consume a CAPTCHA challenge from Redis (single-use).
    Returns False if missing, expired, or mismatched.
    """
    if not captcha_id or not captcha_answer:
        return False
    cleaned_id = captcha_id.strip()
    cleaned_answer = captcha_answer.strip()
    if not cleaned_id or not cleaned_answer:
        return False

    expected = await redis.get_and_delete_str(RedisKeys.captcha(cleaned_id))
    if expected is None:
        return False

    return hmac.compare_digest(expected.strip().lower(), cleaned_answer.lower())
