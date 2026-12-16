from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.schemas.wallet import WalletBalanceResponse

CheckInDayStatus = Literal["claimed", "claimable", "incomplete", "locked"]


class CheckInDayTier(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    day: int
    label: str
    rewardBDT: float
    minDepositBDT: float
    minWagerBDT: float
    requirementText: str
    status: CheckInDayStatus
    claimedAt: datetime | None = None


class DailyCheckInStatusResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    todayDate: str
    currentStreak: int
    nextDay: int
    checkedInToday: bool
    canCheckInToday: bool
    streakResetNotice: bool
    todayDepositBDT: float
    todayWagerBDT: float
    requiredDepositBDT: float
    requiredWagerBDT: float
    depositRemainingBDT: float
    wagerRemainingBDT: float
    blockingReason: str | None = None
    days: list[CheckInDayTier]


class DailyCheckInClaimResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    claimedDay: int
    rewardBDT: float
    message: str
    balance: WalletBalanceResponse
    status: DailyCheckInStatusResponse
