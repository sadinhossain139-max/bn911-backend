from enum import StrEnum


class VipTierName(StrEnum):
    BRONZE = "Bronze"
    SILVER = "Silver"
    GOLD = "Gold"
    PLATINUM = "Platinum"
    DIAMOND = "Diamond"


class KycStatus(StrEnum):
    UNVERIFIED = "unverified"
    PENDING = "pending"
    VERIFIED = "verified"


class PaymentMethod(StrEnum):
    BKASH = "bkash"
    NAGAD = "nagad"
    ROCKET = "rocket"
    BANK = "bank"
    CARD = "card"
    CRYPTO = "crypto"


class TransactionType(StrEnum):
    DEPOSIT = "deposit"
    WITHDRAW = "withdraw"
    BET = "bet"
    WIN = "win"
    BONUS = "bonus"
    ROLLBACK = "rollback"


class TransactionStatus(StrEnum):
    COMPLETED = "completed"
    PENDING = "pending"
    PROCESSING = "processing"
    FAILED = "failed"


class GameCategory(StrEnum):
    CASINO = "casino"
    SLOTS = "slots"
    LIVE_CASINO = "live-casino"
    CRASH = "crash"
    SPORTS = "sports"


class GameBadge(StrEnum):
    NEW = "NEW"
    HOT = "HOT"
    EXCLUSIVE = "EXCLUSIVE"


class Volatility(StrEnum):
    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"


class GameSessionStatus(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    CLOSED = "closed"


class PromotionCategory(StrEnum):
    WELCOME = "welcome"
    RELOAD = "reload"
    CASHBACK = "cashback"
    TOURNAMENT = "tournament"


class UserPromotionStatus(StrEnum):
    OPTED_IN = "opted_in"
    COMPLETED = "completed"
    EXPIRED = "expired"
    FORFEITED = "forfeited"


class NotificationCategory(StrEnum):
    WALLET = "wallet"
    PROMO = "promo"
    SYSTEM = "system"
    SAFETY = "safety"


class SupportTicketStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"
