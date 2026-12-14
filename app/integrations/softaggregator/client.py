from __future__ import annotations

from typing import Any, Literal

from fastapi import HTTPException, status
import httpx

from app.core.config import Settings, get_settings


class SoftAggregatorClient:
    """
    Official SoftAggregator JSON POST client (`POST {base_url}` with
    `api_login`, `api_password`, `method`).
    - sandbox mode: zero external HTTP calls; returns internal /mock-frame/{slug}.
    - live mode: posts to https://api.softaggregator.com/api/v1 with 10s timeout.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    async def _post_method(
        self,
        method: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "api_login": self._settings.softaggregator_api_login,
            "api_password": self._settings.softaggregator_api_password,
            "method": method,
        }
        if params:
            payload.update(params)

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    self._settings.softaggregator_base_url,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )
                resp.raise_for_status()
                data = resp.json()
                return data if isinstance(data, dict) else {"response": data}
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Game provider API is temporarily unavailable.",
            ) from exc

    async def get_game_list(
        self,
        *,
        currency: str = "BDT",
        country: str = "BD",
    ) -> dict[str, Any]:
        if self._settings.softaggregator_mode == "sandbox":
            return {"error": 0, "response": []}
        return await self._post_method(
            "getGameList",
            {"currency": currency, "country": country},
        )

    async def get_provider_list(self) -> dict[str, Any]:
        if self._settings.softaggregator_mode == "sandbox":
            return {"error": 0, "response": []}
        return await self._post_method("getProviderList")

    async def create_player(
        self,
        *,
        username: str,
        email: str | None = None,
        phone: str,
        currency: str = "BDT",
    ) -> dict[str, Any]:
        if self._settings.softaggregator_mode == "sandbox":
            return {"error": 0, "response": {"username": username, "currency": currency}}
        return await self._post_method(
            "createPlayer",
            {
                "username": username,
                "email": email or "",
                "phone": phone,
                "currency": currency,
            },
        )

    async def launch_game(
        self,
        *,
        username: str,
        game_id: str,
        game_slug: str,
        session_token: str,
        currency: str = "BDT",
        device: Literal["desktop", "mobile"] = "desktop",
        lang: str = "en",
        homeurl: str = "http://localhost:3000",
    ) -> dict[str, str]:
        if self._settings.softaggregator_mode == "sandbox":
            return {
                "aggregator_session_id": f"sa_sbx_{session_token[:12]}",
                "launch_url": f"/mock-frame/{game_slug}?sessionId={session_token}",
            }

        data = await self._post_method(
            "getGame",
            {
                "username": username,
                "game_id": game_id,
                "currency": currency,
                "device": device,
                "lang": lang,
                "homeurl": homeurl,
            },
        )
        launch_url = data.get("response") or data.get("launch_url") or data.get("url")
        if isinstance(launch_url, dict):
            launch_url = launch_url.get("url") or launch_url.get("launch_url")
        if not isinstance(launch_url, str) or not launch_url:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Invalid launch URL received from SoftAggregator.",
            )

        return {
            "aggregator_session_id": str(data.get("session_id") or f"sa_live_{session_token[:12]}"),
            "launch_url": launch_url,
        }

    async def launch_game_demo(
        self,
        *,
        game_id: str,
        game_slug: str,
        lang: str = "en",
        homeurl: str = "http://localhost:3000",
    ) -> dict[str, str]:
        if self._settings.softaggregator_mode == "sandbox":
            return {"launch_url": f"/mock-frame/{game_slug}?demo=1"}

        data = await self._post_method(
            "getGameDemo",
            {
                "game_id": game_id,
                "lang": lang,
                "homeurl": homeurl,
            },
        )
        launch_url = data.get("response") or data.get("launch_url") or data.get("url")
        if not isinstance(launch_url, str) or not launch_url:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Invalid demo URL received from SoftAggregator.",
            )
        return {"launch_url": launch_url}
