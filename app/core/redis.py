import json
import time
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from app.core.config import get_settings


class RedisKeys:
    """Namespaced BN911 Redis key builders."""

    CRASH_HISTORY = "bn911:crash:history"
    CRASH_BETS = "bn911:crash:bets"
    JACKPOT = "bn911:jackpot"
    WINNERS = "bn911:winners"

    @staticmethod
    def balance(user_id: str) -> str:
        return f"bn911:balance:{user_id}"

    @staticmethod
    def session(token: str) -> str:
        return f"bn911:session:{token}"

    @staticmethod
    def jwt_revoked(jti: str) -> str:
        return f"bn911:jwt:revoked:{jti}"

    @staticmethod
    def captcha(captcha_id: str) -> str:
        return f"bn911:captcha:{captcha_id}"

    @staticmethod
    def verification(user_id: str, channel: str) -> str:
        return f"bn911:verify:{user_id}:{channel}"

    @staticmethod
    def verification_cooldown(user_id: str, channel: str) -> str:
        return f"bn911:verify:cd:{user_id}:{channel}"

    @staticmethod
    def forgot_password_otp(user_id: str) -> str:
        return f"bn911:pwdreset:otp:{user_id}"

    @staticmethod
    def forgot_password_cooldown(user_id: str) -> str:
        return f"bn911:pwdreset:cd:{user_id}"

    @staticmethod
    def forgot_password_token(reset_token: str) -> str:
        return f"bn911:pwdreset:tok:{reset_token}"

    @staticmethod
    def forgot_password_ip_rl(client_ip: str) -> str:
        return f"bn911:pwdreset:rl:{client_ip}"


class _InMemoryRedisFallback:
    """
    Development-only in-memory fallback used ONLY when APP_ENV != 'production'
    and REDIS_URL is unset. Never silently masks a missing Redis URL in production.
    """

    def __init__(self) -> None:
        self._store: dict[str, tuple[str, float | None]] = {}

    def _purge_if_expired(self, key: str) -> None:
        item = self._store.get(key)
        if item is None:
            return
        _, expires_at = item
        if expires_at is not None and time.monotonic() >= expires_at:
            self._store.pop(key, None)

    async def get(self, key: str) -> str | None:
        self._purge_if_expired(key)
        item = self._store.get(key)
        return item[0] if item is not None else None

    async def getdel(self, key: str) -> str | None:
        self._purge_if_expired(key)
        item = self._store.pop(key, None)
        return item[0] if item is not None else None

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        expires_at = (time.monotonic() + ex) if ex is not None else None
        self._store[key] = (value, expires_at)
        return True

    async def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self._store:
                self._store.pop(key, None)
                removed += 1
        return removed

    async def incrbyfloat(self, key: str, amount: float) -> float:
        self._purge_if_expired(key)
        current_raw = await self.get(key)
        current = float(current_raw) if current_raw is not None else 0.0
        updated = current + amount
        self._store[key] = (str(updated), None)
        return updated

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        self._store.clear()


class RedisClient:
    """Async Redis wrapper with JSON helpers and dev-only in-memory fallback."""

    def __init__(self) -> None:
        self._client: Redis | _InMemoryRedisFallback | None = None
        self._is_fallback: bool = False

    @property
    def is_fallback(self) -> bool:
        return self._is_fallback

    def connect(self) -> None:
        if self._client is not None:
            return

        settings = get_settings()
        if settings.redis_url:
            self._client = Redis.from_url(
                settings.redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            self._is_fallback = False
        elif settings.app_env != "production":
            self._client = _InMemoryRedisFallback()
            self._is_fallback = True
        else:
            raise RuntimeError(
                "REDIS_URL is required in production; in-memory fallback is disallowed."
            )

    def _ensure_client(self) -> Redis | _InMemoryRedisFallback:
        if self._client is None:
            self.connect()
        assert self._client is not None
        return self._client

    async def get_str(self, key: str) -> str | None:
        client = self._ensure_client()
        raw = await client.get(key)
        return str(raw) if raw is not None else None

    async def set_str(
        self, key: str, value: str, ttl_seconds: int | None = None
    ) -> bool:
        client = self._ensure_client()
        result = await client.set(key, value, ex=ttl_seconds)
        return bool(result)

    async def get_and_delete_str(self, key: str) -> str | None:
        client = self._ensure_client()
        try:
            raw = await client.getdel(key)
            return str(raw) if raw is not None else None
        except (AttributeError, ResponseError):
            raw = await client.get(key)
            if raw is not None:
                await client.delete(key)
            return str(raw) if raw is not None else None

    async def get_json(self, key: str) -> Any | None:
        client = self._ensure_client()
        raw = await client.get(key)
        if raw is None:
            return None
        return json.loads(raw)

    async def set_json(
        self, key: str, value: Any, ttl_seconds: int | None = None
    ) -> bool:
        client = self._ensure_client()
        serialized = json.dumps(value, default=str)
        result = await client.set(key, serialized, ex=ttl_seconds)
        return bool(result)

    async def delete(self, *keys: str) -> int:
        if not keys:
            return 0
        client = self._ensure_client()
        return int(await client.delete(*keys))

    async def incr_by_float(self, key: str, amount: float) -> float:
        client = self._ensure_client()
        return float(await client.incrbyfloat(key, amount))

    async def ping(self) -> tuple[bool, str]:
        try:
            client = self._ensure_client()
            ok = bool(await client.ping())
            mode = "in-memory-fallback" if self._is_fallback else "redis"
            return ok, mode
        except Exception as exc:
            return False, str(exc)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
            self._is_fallback = False


redis_client = RedisClient()
