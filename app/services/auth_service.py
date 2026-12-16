from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import secrets
from typing import Any, Literal
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redis import RedisClient, RedisKeys
from app.core.security import (
    TokenError,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    normalize_bd_phone,
    verify_password,
)
from app.models import (
    KycStatus,
    ResponsibleGamingSetting,
    User,
    UserEWallet,
    VipTierConfig,
    VipTierName,
    Wallet,
)
from app.schemas.auth import AuthResponse, LoginRequest, RegisterRequest, UserProfileResponse
from app.services.captcha_service import (
    CAPTCHA_ERROR_MESSAGE_BN,
    verify_and_consume_captcha,
)

LOGIN_MAX_ATTEMPTS = 10
LOGIN_WINDOW_SECONDS = 15 * 60
_REFERRAL_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _rate_limit_key(identifier: str, client_ip: str) -> str:
    return f"bn911:auth:rl:{identifier.strip().lower()}:{client_ip}"


def _remaining_ttl_seconds(exp_claim: Any) -> int:
    now_ts = int(datetime.now(timezone.utc).timestamp())
    return max(1, int(exp_claim) - now_ts)


def _matches_admin_bootstrap(
    email: str | None = None,
    phone: str | None = None,
) -> bool:
    settings = get_settings()
    bootstrap_email = settings.admin_bootstrap_email
    if bootstrap_email and email:
        if email.strip().lower() == bootstrap_email.strip().lower():
            return True

    bootstrap_phone = settings.admin_bootstrap_phone
    if bootstrap_phone and phone:
        try:
            normalized_bootstrap = normalize_bd_phone(bootstrap_phone)
        except ValueError:
            normalized_bootstrap = bootstrap_phone.strip()
        try:
            normalized_user_phone = normalize_bd_phone(phone)
        except ValueError:
            normalized_user_phone = phone.strip()
        if normalized_user_phone == normalized_bootstrap:
            return True

    return False


async def generate_unique_referral_code(db: AsyncSession) -> str:
    """Generate a unique 8-character BNxxxxxx uppercase referral code."""
    for _ in range(20):
        suffix = "".join(secrets.choice(_REFERRAL_ALPHABET) for _ in range(6))
        candidate = f"BN{suffix}"
        exists = await db.scalar(
            select(User.id).where(func.upper(User.referral_code) == candidate)
        )
        if exists is None:
            return candidate
    return f"BN{secrets.token_hex(3).upper()}"


async def generate_unique_account_number(
    db: AsyncSession,
    *,
    ensure_bn_username_free: bool = False,
) -> str:
    """Generate a unique 8-digit numeric account number starting with 911."""
    for _ in range(50):
        candidate = f"911{secrets.randbelow(90000) + 10000}"
        if ensure_bn_username_free:
            exists = await db.scalar(
                select(User.id).where(
                    or_(
                        User.account_number == candidate,
                        func.lower(User.username) == f"bn{candidate}",
                    )
                )
            )
        else:
            exists = await db.scalar(
                select(User.id).where(User.account_number == candidate)
            )
        if exists is None:
            return candidate

    for _ in range(20):
        candidate = f"911{secrets.randbelow(900000) + 100000}"
        if ensure_bn_username_free:
            exists = await db.scalar(
                select(User.id).where(
                    or_(
                        User.account_number == candidate,
                        func.lower(User.username) == f"bn{candidate}",
                    )
                )
            )
        else:
            exists = await db.scalar(
                select(User.id).where(User.account_number == candidate)
            )
        if exists is None:
            return candidate

    return f"911{secrets.randbelow(900000) + 100000}"


async def build_user_profile(
    db: AsyncSession,
    user: User,
) -> UserProfileResponse:
    """Serialize User into frontend-aligned camelCase UserProfileResponse with VIP progress."""
    needs_commit = False
    if not user.referral_code:
        user.referral_code = await generate_unique_referral_code(db)
        needs_commit = True
    if not user.account_number:
        user.account_number = await generate_unique_account_number(db)
        needs_commit = True
    if needs_commit:
        await db.commit()
        await db.refresh(user)

    tiers_result = await db.execute(
        select(VipTierConfig).order_by(VipTierConfig.rank_order.asc())
    )
    tiers = list(tiers_result.scalars().all())

    progress_percent = 0
    if tiers:
        current_idx = next(
            (idx for idx, tier in enumerate(tiers) if tier.name == user.vip_tier),
            0,
        )
        if current_idx >= len(tiers) - 1:
            progress_percent = 100
        else:
            current_min = tiers[current_idx].min_wager_bdt
            next_min = tiers[current_idx + 1].min_wager_bdt
            span = next_min - current_min
            if span > Decimal("0.00"):
                earned = max(Decimal("0.00"), user.total_wagered_bdt - current_min)
                ratio = min(Decimal("1"), earned / span)
                progress_percent = int((ratio * Decimal("100")).quantize(Decimal("1")))

    bound_ewallets_count = int(
        await db.scalar(
            select(func.count(UserEWallet.id)).where(UserEWallet.user_id == user.id)
        )
        or 0
    )

    security_score = 0
    if user.withdrawer_name and user.display_name:
        security_score += 20
    if bound_ewallets_count > 0:
        security_score += 20
    if user.withdraw_password_hash:
        security_score += 20
    if user.phone_verified:
        security_score += 20
    if user.email_verified:
        security_score += 20

    security_level: Literal["Low", "Medium", "High"]
    if security_score >= 80:
        security_level = "High"
    elif security_score >= 40:
        security_level = "Medium"
    else:
        security_level = "Low"

    return UserProfileResponse(
        id=str(user.id),
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        phone=user.phone,
        vip_tier=user.vip_tier,
        vip_progress_percent=progress_percent,
        totalWageredBDT=float(user.total_wagered_bdt),
        kyc_status=user.kyc_status,
        is_age_verified=user.is_age_verified,
        is_admin=user.is_admin,
        referral_code=user.referral_code,
        account_number=user.account_number,
        has_withdraw_password=bool(user.withdraw_password_hash),
        withdrawer_name=user.withdrawer_name,
        facebook_id=user.facebook_id,
        google_account=user.google_account,
        whatsapp_number=user.whatsapp_number,
        phone_verified=bool(user.phone_verified),
        email_verified=bool(user.email_verified),
        bound_ewallets_count=bound_ewallets_count,
        security_score=security_score,
        security_level=security_level,
        joined_at=user.created_at,
    )


async def register_user(
    db: AsyncSession,
    redis: RedisClient,
    payload: RegisterRequest,
) -> AuthResponse:
    """Atomically register a verified 18+ player with a BDT wallet and RG settings."""
    if (
        not payload.is_adult_confirmed
        or payload.is_age_verified is False
        or not payload.accepted_terms
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="18+ age verification and terms acceptance are required.",
        )

    settings = get_settings()
    captcha_required = (
        settings.app_env == "production"
        or (settings.captcha_enabled and settings.app_env != "test")
    )
    captcha_submitted = (
        payload.captcha_id is not None or payload.captcha_answer is not None
    )
    if captcha_required or captcha_submitted:
        captcha_ok = await verify_and_consume_captcha(
            redis,
            payload.captcha_id,
            payload.captcha_answer,
        )
        if not captcha_ok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=CAPTCHA_ERROR_MESSAGE_BN,
            )

    local_phone = f"0{payload.phone[4:]}"
    existing_phone = await db.scalar(
        select(User.id).where(User.phone.in_([payload.phone, local_phone]))
    )
    if existing_phone is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Mobile number is already registered.",
        )

    if payload.email is not None:
        existing_email = await db.scalar(
            select(User.id).where(func.lower(User.email) == payload.email.lower())
        )
        if existing_email is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email address is already registered.",
            )

    if payload.username is not None:
        existing_username = await db.scalar(
            select(User.id).where(func.lower(User.username) == payload.username.lower())
        )
        if existing_username is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Username is already registered.",
            )
        new_account_number = await generate_unique_account_number(db)
        effective_username = payload.username
        effective_display_name = (payload.display_name or effective_username).strip()
    else:
        new_account_number = await generate_unique_account_number(
            db, ensure_bn_username_free=True
        )
        effective_username = f"BN{new_account_number}"
        effective_display_name = (
            payload.display_name.strip()
            if payload.display_name
            else f"Player {new_account_number[-4:]}"
        )

    referred_by_id: uuid.UUID | None = None
    if payload.referral_code:
        referrer_id = await db.scalar(
            select(User.id).where(
                func.upper(User.referral_code) == payload.referral_code.upper(),
                User.is_active.is_(True),
            )
        )
        if referrer_id is not None:
            referred_by_id = referrer_id

    now = datetime.now(timezone.utc)
    user_id = uuid.uuid4()
    new_referral_code = await generate_unique_referral_code(db)
    grant_admin = _matches_admin_bootstrap(email=payload.email, phone=payload.phone)

    user = User(
        id=user_id,
        username=effective_username,
        display_name=effective_display_name,
        email=payload.email,
        phone=payload.phone,
        password_hash=hash_password(payload.password),
        vip_tier=VipTierName.BRONZE,
        total_wagered_bdt=Decimal("0.00"),
        kyc_status=KycStatus.UNVERIFIED,
        is_age_verified=True,
        is_active=True,
        is_admin=grant_admin,
        referral_code=new_referral_code,
        referred_by_user_id=referred_by_id,
        account_number=new_account_number,
        withdraw_password_hash=None,
        created_at=now,
        updated_at=now,
    )
    wallet = Wallet(
        id=uuid.uuid4(),
        user_id=user_id,
        currency="BDT",
        available_bdt=Decimal("0.00"),
        bonus_bdt=Decimal("0.00"),
        locked_bdt=Decimal("0.00"),
        updated_at=now,
    )
    rg_settings = ResponsibleGamingSetting(
        user_id=user_id,
        daily_deposit_limit_bdt=None,
        weekly_loss_limit_bdt=None,
        daily_wager_limit_bdt=None,
        pending_limit_changes=None,
        session_reminder_minutes=60,
        cooling_off_until=None,
        self_excluded_until=None,
        updated_at=now,
    )

    db.add_all([user, wallet, rg_settings])
    await db.commit()
    await db.refresh(user)

    access_token, _, expires_in = create_access_token(str(user.id))
    refresh_token, _, _ = create_refresh_token(str(user.id))
    profile = await build_user_profile(db, user)

    return AuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=expires_in,
        user=profile,
    )


async def login_user(
    db: AsyncSession,
    redis: RedisClient,
    payload: LoginRequest,
    client_ip: str,
) -> AuthResponse:
    """Authenticate a player by BD phone, account number, username, or email with Redis rate limiting."""
    identifier = payload.identifier.strip()
    normalized_phone: str | None = None
    if "@" not in identifier:
        try:
            normalized_phone = normalize_bd_phone(identifier)
        except ValueError:
            normalized_phone = None

    rl_identifier = normalized_phone if normalized_phone is not None else identifier
    rl_key = _rate_limit_key(rl_identifier, client_ip)

    rl_data = await redis.get_json(rl_key)
    attempts = int(rl_data.get("attempts", 0)) if isinstance(rl_data, dict) else 0
    if attempts >= LOGIN_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again in 15 minutes.",
        )

    user: User | None = None
    if "@" in identifier:
        user = await db.scalar(
            select(User).where(func.lower(User.email) == identifier.lower())
        )
    else:
        if normalized_phone is not None:
            local_phone = f"0{normalized_phone[4:]}"
            user = await db.scalar(
                select(User).where(User.phone.in_([normalized_phone, local_phone]))
            )

        if user is None:
            user = await db.scalar(
                select(User).where(User.account_number == identifier)
            )

        if user is None:
            user = await db.scalar(
                select(User).where(func.lower(User.username) == identifier.lower())
            )

    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        await redis.set_json(
            rl_key,
            {"attempts": attempts + 1},
            ttl_seconds=LOGIN_WINDOW_SECONDS,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials.",
        )

    await redis.delete(rl_key)

    if _matches_admin_bootstrap(email=user.email, phone=user.phone) and not user.is_admin:
        user.is_admin = True
        user.updated_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(user)

    access_token, _, expires_in = create_access_token(str(user.id))
    refresh_token, _, _ = create_refresh_token(str(user.id))
    profile = await build_user_profile(db, user)

    return AuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=expires_in,
        user=profile,
    )


async def refresh_session(
    db: AsyncSession,
    redis: RedisClient,
    refresh_token: str,
) -> AuthResponse:
    """Validate and rotate a refresh token, immediately revoking the previous jti."""
    try:
        payload = decode_token(refresh_token, expected_type="refresh")
    except TokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc

    jti = str(payload["jti"])
    revoked = await redis.get_json(RedisKeys.jwt_revoked(jti))
    if revoked is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked.",
        )

    try:
        user_uuid = uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token subject.",
        ) from exc

    user = await db.scalar(select(User).where(User.id == user_uuid))
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is inactive or unavailable.",
        )

    # Rotate: immediately revoke the consumed refresh token for its remaining lifetime
    await redis.set_json(
        RedisKeys.jwt_revoked(jti),
        {"revoked": True, "reason": "rotated"},
        ttl_seconds=_remaining_ttl_seconds(payload["exp"]),
    )

    new_access, _, expires_in = create_access_token(str(user.id))
    new_refresh, _, _ = create_refresh_token(str(user.id))
    profile = await build_user_profile(db, user)

    return AuthResponse(
        access_token=new_access,
        refresh_token=new_refresh,
        expires_in=expires_in,
        user=profile,
    )


async def logout_session(
    redis: RedisClient,
    access_payload: dict[str, Any],
    refresh_token: str | None = None,
) -> None:
    """Revoke the active access token (and optional refresh token) in Redis."""
    access_jti = str(access_payload["jti"])
    await redis.set_json(
        RedisKeys.jwt_revoked(access_jti),
        {"revoked": True, "reason": "logout"},
        ttl_seconds=_remaining_ttl_seconds(access_payload["exp"]),
    )

    if refresh_token:
        try:
            refresh_payload = decode_token(refresh_token, expected_type="refresh")
            refresh_jti = str(refresh_payload["jti"])
            await redis.set_json(
                RedisKeys.jwt_revoked(refresh_jti),
                {"revoked": True, "reason": "logout"},
                ttl_seconds=_remaining_ttl_seconds(refresh_payload["exp"]),
            )
        except TokenError:
            pass
