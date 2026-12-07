from __future__ import annotations

import time

from httpx import AsyncClient
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.seed import SEED_GAMES
from app.integrations.softaggregator.security import compute_md5_key
from app.models import Game


@pytest.mark.asyncio
async def test_full_e2e_player_and_softaggregator_lifecycle(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """
    Full HTTP lifecycle verification:
    Register 18+ -> Deposit ৳5,000 -> Launch super-ace -> SoftAggregator GET balance (500000 paisa)
    -> debit 50000 paisa (৳500) -> credit 125000 paisa (৳1,250) -> GET /wallet/balance == ৳5,750.00
    -> POST /auth/logout revokes access token -> GET /auth/me returns 401.
    """
    async with db_session_factory() as session:
        session.add(Game(**SEED_GAMES[0]))
        await session.commit()

    # 1. Register 18+ player
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "username": "e2e_player911",
            "email": "e2e_player@example.com",
            "phone": "01710009988",
            "password": "E2EStrongPassword!",
            "is_age_verified": True,
            "accepted_terms": True,
        },
    )
    assert reg.status_code == 201, reg.text
    access_token = reg.json()["access_token"]
    refresh_token = reg.json()["refresh_token"]
    username = reg.json()["user"]["username"]
    headers = {"Authorization": f"Bearer {access_token}"}

    # 2. Deposit ৳5,000
    dep = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "5000.00", "method": "bkash", "accountRef": "01710009988"},
        headers={**headers, "Idempotency-Key": "e2e-dep-5000"},
    )
    assert dep.status_code == 201, dep.text
    assert dep.json()["balance"]["availableBDT"] == 5000.0

    # 3. Launch super-ace session
    sess = await client.post(
        "/api/v1/games/super-ace/session",
        json={"device": "desktop"},
        headers=headers,
    )
    assert sess.status_code == 200, sess.text
    assert sess.json()["gameSlug"] == "super-ace"
    assert sess.json()["serverBalanceBDT"] == 5000.0

    # Helper for signed SoftAggregator GET params
    settings = get_settings()

    def sign(params: dict[str, str]) -> dict[str, str]:
        ts = str(int(time.time()))
        return {
            **params,
            "timestamp": ts,
            "key": compute_md5_key(ts, settings.softaggregator_salt_key),
        }

    # 4. Signed SoftAggregator GET balance -> 500000 paisa
    sa_bal = await client.get(
        "/api/v1/callbacks/softaggregator",
        params=sign({"username": username, "currency": "BDT", "action": "balance"}),
    )
    assert sa_bal.status_code == 200
    assert sa_bal.json() == {"error": 0, "balance": 500000}

    # 5. Signed debit 50000 paisa (৳500) -> 450000 paisa
    sa_deb = await client.get(
        "/api/v1/callbacks/softaggregator",
        params=sign(
            {
                "username": username,
                "currency": "BDT",
                "action": "debit",
                "amount": "50000",
                "call_id": "e2e-call-deb-1",
                "round_id": "e2e-rnd-1",
                "game_id": "sa_jili_super_ace",
            }
        ),
    )
    assert sa_deb.json() == {"error": 0, "balance": 450000}

    # 6. Signed credit 125000 paisa (৳1,250) -> 575000 paisa
    sa_cred = await client.get(
        "/api/v1/callbacks/softaggregator",
        params=sign(
            {
                "username": username,
                "currency": "BDT",
                "action": "credit",
                "amount": "125000",
                "call_id": "e2e-call-cred-1",
                "round_id": "e2e-rnd-1",
                "game_id": "sa_jili_super_ace",
            }
        ),
    )
    assert sa_cred.json() == {"error": 0, "balance": 575000}

    # 7. Final GET /api/v1/wallet/balance == ৳5,750.00
    final_bal = await client.get("/api/v1/wallet/balance", headers=headers)
    assert final_bal.status_code == 200
    assert final_bal.json()["availableBDT"] == 5750.0

    # 8. POST /api/v1/auth/logout revokes token -> GET /auth/me returns 401
    logout_res = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": refresh_token},
        headers=headers,
    )
    assert logout_res.status_code == 200

    me_after = await client.get("/api/v1/auth/me", headers=headers)
    assert me_after.status_code == 401
