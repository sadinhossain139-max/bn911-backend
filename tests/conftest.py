from __future__ import annotations

from collections.abc import AsyncGenerator, Iterator

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

from app.api.deps import get_redis
from app.core.config import get_settings
from app.core.database import Base, get_db
from app.core.redis import RedisClient
from app.core.seed import SEED_VIP_TIERS
from app.main import app
from app.models import VipTierConfig


@pytest.fixture(autouse=True)
def _configure_test_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("CAPTCHA_ENABLED", "false")
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


# Adapt PostgreSQL-specific column DDL for offline SQLite test engine
# without modifying production PostgreSQL ORM models.
@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type: JSONB, _compiler: object, **_kw: object) -> str:
    return "JSON"


@compiles(PG_UUID, "sqlite")
def _compile_uuid_sqlite(_type: PG_UUID, _compiler: object, **_kw: object) -> str:
    return "CHAR(36)"


@pytest_asyncio.fixture
async def db_session_factory() -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        autocommit=False,
    )

    async with session_factory() as seed_session:
        for tier in SEED_VIP_TIERS:
            seed_session.add(VipTierConfig(**tier))
        await seed_session.commit()

    yield session_factory
    await engine.dispose()


@pytest_asyncio.fixture
async def test_redis() -> AsyncGenerator[RedisClient, None]:
    client = RedisClient()
    client.connect()
    yield client
    await client.close()


@pytest_asyncio.fixture
async def client(
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> AsyncGenerator[AsyncClient, None]:
    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as session:
            yield session

    def _override_get_redis() -> RedisClient:
        return test_redis

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_redis] = _override_get_redis

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()
