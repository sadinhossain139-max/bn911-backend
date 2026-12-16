from fastapi import APIRouter

from app.api.v1.admin import router as admin_router
from app.api.v1.auth import router as auth_router
from app.api.v1.callbacks.softaggregator import (
    router as softaggregator_callback_router,
)
from app.api.v1.cms import router as cms_router
from app.api.v1.crash import router as crash_router
from app.api.v1.games import router as games_router
from app.api.v1.kyc import router as kyc_router
from app.api.v1.lobby import router as lobby_router
from app.api.v1.notifications import router as notifications_router
from app.api.v1.profile import router as profile_router
from app.api.v1.promotions import router as promotions_router
from app.api.v1.referral import router as referral_router
from app.api.v1.responsible_gaming import router as rg_router
from app.api.v1.rewards import router as rewards_router
from app.api.v1.sessions import router as sessions_router
from app.api.v1.support import router as support_router
from app.api.v1.vip import router as vip_router
from app.api.v1.wallet import router as wallet_router

api_v1_router = APIRouter()
api_v1_router.include_router(auth_router)
api_v1_router.include_router(wallet_router)
api_v1_router.include_router(profile_router)
api_v1_router.include_router(rg_router)
api_v1_router.include_router(sessions_router)
api_v1_router.include_router(games_router)
api_v1_router.include_router(lobby_router)
api_v1_router.include_router(crash_router)
api_v1_router.include_router(promotions_router)
api_v1_router.include_router(rewards_router)
api_v1_router.include_router(vip_router)
api_v1_router.include_router(kyc_router)
api_v1_router.include_router(notifications_router)
api_v1_router.include_router(support_router)
api_v1_router.include_router(cms_router)
api_v1_router.include_router(referral_router)
api_v1_router.include_router(admin_router)
api_v1_router.include_router(softaggregator_callback_router)
