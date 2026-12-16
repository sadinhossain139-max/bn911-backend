from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.models import (
    CrashRound,
    Game,
    GameBadge,
    GameCategory,
    HeroBanner,
    PaymentChannel,
    Promotion,
    PromotionCategory,
    SiteNotice,
    VipTierConfig,
    VipTierName,
    Volatility,
)


def _game_seed(
    slug: str,
    aggregator_game_id: str,
    title: str,
    provider_name: str,
    provider_slug: str,
    category: GameCategory,
    accent_color: str,
    rtp: str,
    volatility: Volatility,
    min_bet_bdt: str,
    max_bet_bdt: str,
    description: str,
    rules_summary: str,
    badge: GameBadge | None = None,
    is_featured: bool = False,
    is_popular: bool = False,
) -> dict[str, Any]:
    return {
        "slug": slug,
        "aggregator_game_id": aggregator_game_id,
        "title": title,
        "provider_name": provider_name,
        "provider_slug": provider_slug,
        "category": category,
        "thumbnail_url": f"/assets/games/{slug}.svg",
        "accent_color": accent_color,
        "rtp": Decimal(rtp),
        "volatility": volatility,
        "badge": badge,
        "is_featured": is_featured,
        "is_popular": is_popular,
        "is_active": True,
        "min_bet_bdt": Decimal(min_bet_bdt),
        "max_bet_bdt": Decimal(max_bet_bdt),
        "description": description,
        "rules_summary": rules_summary,
    }


SEED_GAMES: list[dict[str, Any]] = [
    _game_seed("super-ace", "sa_jili_super_ace", "Super Ace", "JILI", "jili", GameCategory.SLOTS, "#F5C542", "97.00", Volatility.MEDIUM, "10.00", "25000.00", "Classic card-themed cascading reel slot featuring golden symbols that transform into wild jokers.", "1,024 ways to win with combo multipliers up to 10x in Free Games.", GameBadge.HOT, True, True),
    _game_seed("fortune-gems", "sa_jili_fortune_gems", "Fortune Gems", "JILI", "jili", GameCategory.SLOTS, "#00E5FF", "97.00", Volatility.LOW, "10.00", "20000.00", "Fast-paced 3x3 gem reel slot paired with a dedicated 4th multiplier reel.", "5 fixed paylines multiplied by the highlighted 4th reel value (1x–15x).", GameBadge.HOT, True, True),
    _game_seed("aviator", "sa_spribe_aviator", "Aviator", "Spribe", "spribe", GameCategory.CRASH, "#EF4444", "97.00", Volatility.HIGH, "20.00", "50000.00", "Shared multiplayer crash curve where an ascending aircraft drives a live multiplier until fly-away.", "Place one or two bets before takeoff and cash out before crash; settled via shared server rounds.", GameBadge.HOT, True, True),
    _game_seed("crazy-time", "sa_evo_crazy_time", "Crazy Time", "Evolution", "evolution", GameCategory.LIVE_CASINO, "#A855F7", "96.08", Volatility.HIGH, "50.00", "100000.00", "Interactive live money-wheel game show featuring Top Slot multipliers and four studio bonus rounds.", "Wager on numbers (1, 2, 5, 10) or bonus segments before the wheel spins.", GameBadge.HOT, True, True),
    _game_seed("gates-of-olympus", "sa_pp_gates_olympus", "Gates of Olympus", "Pragmatic Play", "pragmatic-play", GameCategory.SLOTS, "#38BDF8", "96.50", Volatility.HIGH, "20.00", "30000.00", "6x5 pay-anywhere mythological slot with tumbling reels and random multiplier orbs up to 500x.", "Land 8+ matching symbols anywhere on the grid to win; 4+ scatters award 15 Free Spins.", GameBadge.HOT, True, True),
    _game_seed("sweet-bonanza", "sa_pp_sweet_bonanza", "Sweet Bonanza", "Pragmatic Play", "pragmatic-play", GameCategory.SLOTS, "#F472B6", "96.48", Volatility.MEDIUM, "20.00", "25000.00", "Vibrant cluster-tumble slot with candy bomb multipliers during Free Spins.", "8+ identical symbols pay anywhere on the 6x5 board.", None, False, True),
    _game_seed("lightning-roulette", "sa_evo_lightning_roulette", "Lightning Roulette", "Evolution", "evolution", GameCategory.LIVE_CASINO, "#F5C542", "97.30", Volatility.HIGH, "50.00", "150000.00", "European live roulette electrified with 1 to 5 Lucky Numbers boosted by 50x–500x multipliers.", "Single-zero European wheel; straight-up Lucky Numbers pay boosted multipliers.", GameBadge.EXCLUSIVE, True, True),
    _game_seed("live-baccarat-squeeze", "sa_evo_baccarat_squeeze", "Live Baccarat Squeeze", "Evolution", "evolution", GameCategory.LIVE_CASINO, "#22C55E", "98.94", Volatility.LOW, "100.00", "250000.00", "Studio baccarat table with multi-angle card squeeze reveals and full road scorecards.", "Bet on Player, Banker, or Tie plus optional Pair side bets.", None, False, True),
    _game_seed("teen-patti-live", "sa_jdb_teen_patti", "Teen Patti Live", "JDB", "jdb", GameCategory.LIVE_CASINO, "#FB923C", "96.63", Volatility.MEDIUM, "50.00", "100000.00", "South Asian 3-card studio classic played live with Pair Plus and 6-Card Bonus side markets.", "Compare 3-card poker rankings against the dealer.", GameBadge.HOT, True, True),
    _game_seed("andar-bahar", "sa_jdb_andar_bahar", "Andar Bahar", "JDB", "jdb", GameCategory.CASINO, "#14B8A6", "97.85", Volatility.LOW, "50.00", "100000.00", "Fast traditional card-matching table game predicting Andar or Bahar.", "Middle Joker card dealt first; cards alternate until a matching rank lands.", None, False, True),
    _game_seed("mines-pro", "sa_spribe_mines_pro", "Mines Pro", "Spribe", "spribe", GameCategory.CRASH, "#00E5FF", "97.00", Volatility.MEDIUM, "10.00", "40000.00", "Tactical 5x5 grid instant game where each safe gem uncovered increases your multiplier.", "Choose 1–20 mines, uncover stars, and cash out at any step.", GameBadge.NEW, False, True),
    _game_seed("plinko-x", "sa_spribe_plinko_x", "Plinko X", "Spribe", "spribe", GameCategory.CRASH, "#22C55E", "97.00", Volatility.MEDIUM, "10.00", "30000.00", "Peg-board drop game with selectable risk profiles and 12 to 16 rows.", "Release balls from the apex; each pocket pays its displayed multiplier.", None, False, True),
    _game_seed("cricket-live-exchange", "sa_bn911_cricket_live", "Cricket Live Exchange", "BN911 Sports", "bn911-sports", GameCategory.SPORTS, "#22C55E", "96.20", Volatility.MEDIUM, "50.00", "200000.00", "Ball-by-ball live markets for BPL, IPL, and international cricket.", "Odds refresh between deliveries and settle on official match scorecards.", GameBadge.HOT, True, True),
    _game_seed("football-live-odds", "sa_bn911_football_live", "Football Live Odds", "BN911 Sports", "bn911-sports", GameCategory.SPORTS, "#38BDF8", "95.80", Volatility.MEDIUM, "50.00", "200000.00", "Pre-match and in-play football markets across major global leagues.", "Supports 1X2, Asian Handicap, Over/Under goals, and BTTS.", None, False, True),
    _game_seed("blackjack-vip", "sa_evo_blackjack_vip", "Blackjack VIP", "Evolution", "evolution", GameCategory.CASINO, "#F5C542", "99.28", Volatility.LOW, "250.00", "250000.00", "High-limit 7-seat blackjack lounge with Perfect Pairs and 21+3 side bets.", "Dealer stands on all 17s; Blackjack pays 3:2.", GameBadge.EXCLUSIVE, False, False),
    _game_seed("dragon-tiger", "sa_pp_dragon_tiger", "Dragon Tiger", "Pragmatic Play", "pragmatic-play", GameCategory.CASINO, "#EF4444", "96.27", Volatility.LOW, "50.00", "150000.00", "Ultra-fast two-card showdown pitting Dragon against Tiger.", "Higher card wins (King high, Ace low); Ties pay 11:1.", None, False, True),
    _game_seed("mahjong-ways-2", "sa_pg_mahjong_ways_2", "Mahjong Ways 2", "PG Soft", "pg-soft", GameCategory.SLOTS, "#22C55E", "96.95", Volatility.MEDIUM, "10.00", "25000.00", "Mobile-first 5-reel mahjong tile slot with gold-plated symbols and tumble multipliers.", "2,000 ways to win with escalating tumble multipliers up to 10x.", GameBadge.HOT, False, True),
    _game_seed("fortune-tiger", "sa_pg_fortune_tiger", "Fortune Tiger", "PG Soft", "pg-soft", GameCategory.SLOTS, "#FB923C", "96.81", Volatility.MEDIUM, "10.00", "20000.00", "Compact 3x3 festive slot with random Fortune Tiger respins and 10x full-board rewards.", "5 paylines; full matching board awards 10x round multiplier.", None, False, True),
    _game_seed("lucky-neko", "sa_pg_lucky_neko", "Lucky Neko", "PG Soft", "pg-soft", GameCategory.SLOTS, "#F5C542", "96.73", Volatility.MEDIUM, "10.00", "20000.00", "6-reel expanding-ways slot where every Cat symbol adds +2 to the active multiplier.", "Up to 32,400 ways to win; 4 scatters trigger 10 Free Spins.", GameBadge.NEW, False, False),
    _game_seed("boxing-king", "sa_jili_boxing_king", "Boxing King", "JILI", "jili", GameCategory.SLOTS, "#EF4444", "96.50", Volatility.MEDIUM, "10.00", "25000.00", "Ringside 5x5 slot with Free Spin bell scatters and combo multiplier punches.", "88 paylines with cascading combo meters.", None, False, False),
    _game_seed("golden-empire", "sa_jili_golden_empire", "Golden Empire", "JILI", "jili", GameCategory.SLOTS, "#F5C542", "96.50", Volatility.MEDIUM, "10.00", "25000.00", "Ancient temple dynamic-reel slot with framed gold tiles that lock in as multi-use wilds.", "Up to 32,400 ways with persistent wild counters.", None, False, False),
    _game_seed("starlight-princess", "sa_pp_starlight_princess", "Starlight Princess", "Pragmatic Play", "pragmatic-play", GameCategory.SLOTS, "#C084FC", "96.50", Volatility.HIGH, "20.00", "30000.00", "Anime-styled 6x5 tumble slot with winged heart multiplier symbols up to 500x.", "8+ matching gems pay anywhere on the board.", None, False, True),
    _game_seed("wanted-dead-or-a-wild", "sa_hs_wanted_dead_wild", "Wanted Dead or a Wild", "Hacksaw Gaming", "hacksaw-gaming", GameCategory.SLOTS, "#F97316", "96.38", Volatility.HIGH, "20.00", "40000.00", "High-volatility western 5x5 slot packed with expanding VS duel multipliers.", "15 fixed lines with three distinct bonus rounds.", GameBadge.EXCLUSIVE, False, True),
    _game_seed("chaos-crew-ii", "sa_hs_chaos_crew_2", "Chaos Crew II", "Hacksaw Gaming", "hacksaw-gaming", GameCategory.SLOTS, "#00E5FF", "96.27", Volatility.HIGH, "20.00", "35000.00", "Neon street-art 5x5 slot with Cranky Cat multipliers and Epic Drop bonus rounds.", "19 paylines with resetting 3-respin bonus grids.", GameBadge.NEW, False, False),
]

SEED_VIP_TIERS: list[dict[str, Any]] = [
    {
        "name": VipTierName.BRONZE,
        "rank_order": 1,
        "min_wager_bdt": Decimal("0.00"),
        "cashback_percent": Decimal("4.00"),
        "weekly_bonus_bdt": Decimal("500.00"),
        "daily_withdraw_limit_bdt": Decimal("50000.00"),
        "dedicated_host": False,
        "birthday_gift_bdt": Decimal("1000.00"),
        "perks": [
            "4% weekly cashback on net losses",
            "Instant bKash, Nagad & Rocket deposits",
            "24/7 live support access",
        ],
    },
    {
        "name": VipTierName.SILVER,
        "rank_order": 2,
        "min_wager_bdt": Decimal("250000.00"),
        "cashback_percent": Decimal("6.00"),
        "weekly_bonus_bdt": Decimal("1500.00"),
        "daily_withdraw_limit_bdt": Decimal("150000.00"),
        "dedicated_host": False,
        "birthday_gift_bdt": Decimal("3000.00"),
        "perks": [
            "6% weekly cashback on net losses",
            "Priority withdrawal queue",
            "৳1,500 weekly reload bonus eligibility",
        ],
    },
    {
        "name": VipTierName.GOLD,
        "rank_order": 3,
        "min_wager_bdt": Decimal("1000000.00"),
        "cashback_percent": Decimal("8.00"),
        "weekly_bonus_bdt": Decimal("5000.00"),
        "daily_withdraw_limit_bdt": Decimal("350000.00"),
        "dedicated_host": True,
        "birthday_gift_bdt": Decimal("10000.00"),
        "perks": [
            "8% weekly cashback with 3x rollover",
            "Dedicated Bangla & English VIP host",
            "Higher table limits on Evolution & Pragmatic",
        ],
    },
    {
        "name": VipTierName.PLATINUM,
        "rank_order": 4,
        "min_wager_bdt": Decimal("3500000.00"),
        "cashback_percent": Decimal("10.00"),
        "weekly_bonus_bdt": Decimal("15000.00"),
        "daily_withdraw_limit_bdt": Decimal("750000.00"),
        "dedicated_host": True,
        "birthday_gift_bdt": Decimal("25000.00"),
        "perks": [
            "10% weekly cashback with fast settlement",
            "Express bank & MFS withdrawals",
            "Invitations to private BDT tournaments",
        ],
    },
    {
        "name": VipTierName.DIAMOND,
        "rank_order": 5,
        "min_wager_bdt": Decimal("10000000.00"),
        "cashback_percent": Decimal("12.00"),
        "weekly_bonus_bdt": Decimal("40000.00"),
        "daily_withdraw_limit_bdt": Decimal("2000000.00"),
        "dedicated_host": True,
        "birthday_gift_bdt": Decimal("75000.00"),
        "perks": [
            "12% weekly cashback & bespoke reload terms",
            "24/7 personal VIP account manager",
            "Highest daily withdrawal limits (৳20,00,000)",
        ],
    },
]

SEED_PROMOTIONS: list[dict[str, Any]] = [
    {
        "slug": "welcome-deposit-match",
        "title": "100% Welcome Deposit Match",
        "category": PromotionCategory.WELCOME,
        "badge": "NEW PLAYERS",
        "headline_amount": "Up to ৳25,000",
        "summary": "Double your first BDT deposit across eligible slots and crash games with clear, upfront rollover tracking.",
        "wagering_requirement": "15x",
        "min_deposit_bdt": Decimal("500.00"),
        "expires_at": datetime(2027, 1, 31, 23, 59, 59, tzinfo=timezone.utc),
        "terms": [
            "Available once per verified BN911 account on the first deposit of ৳500 or more.",
            "Bonus funds carry a 15x wagering requirement before conversion to withdrawable balance.",
            "Slots contribute 100%; Crash titles contribute 50%; Live Casino contributes 10%.",
        ],
        "is_active": True,
    },
    {
        "slug": "friday-bkash-nagad-reload",
        "title": "Friday bKash & Nagad Reload",
        "category": PromotionCategory.RELOAD,
        "badge": "WEEKLY",
        "headline_amount": "50% up to ৳10,000",
        "summary": "Every Friday, top up with bKash, Nagad, or Rocket to claim a 50% reload boost for weekend sessions.",
        "wagering_requirement": "18x",
        "min_deposit_bdt": Decimal("1000.00"),
        "expires_at": datetime(2027, 3, 31, 23, 59, 59, tzinfo=timezone.utc),
        "terms": [
            "Valid every Friday between 00:00 and 23:59 BST.",
            "Minimum qualifying deposit is ৳1,000; maximum bonus is ৳10,000.",
            "18x wagering requirement applies to the bonus amount only.",
        ],
        "is_active": True,
    },
    {
        "slug": "weekly-net-cashback",
        "title": "Weekly Live & Slots Cashback",
        "category": PromotionCategory.CASHBACK,
        "badge": "LOW ROLLOVER",
        "headline_amount": "Up to 12% Back",
        "summary": "Receive automatic weekly cashback based on your VIP tier every Monday at 12:00 BST.",
        "wagering_requirement": "3x",
        "min_deposit_bdt": Decimal("0.00"),
        "expires_at": datetime(2027, 6, 30, 23, 59, 59, tzinfo=timezone.utc),
        "terms": [
            "Calculated on net settled losses from Monday 00:00 to Sunday 23:59 BST.",
            "Cashback scales by VIP tier from 4% (Bronze) up to 12% (Diamond).",
            "Low 3x rollover requirement; minimum credit threshold is ৳100.",
        ],
        "is_active": True,
    },
    {
        "slug": "aviator-multiplier-leaderboard",
        "title": "Aviator Multiplier Sprint",
        "category": PromotionCategory.TOURNAMENT,
        "badge": "TOURNAMENT",
        "headline_amount": "৳5,00,000 Pool",
        "summary": "Score points based on your highest settled single-round cashout multipliers on Aviator each week.",
        "wagering_requirement": "5x",
        "min_deposit_bdt": Decimal("500.00"),
        "expires_at": datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc),
        "terms": [
            "Minimum qualifying bet per round is ৳50.",
            "Top 100 leaderboard finishers share the ৳5,00,000 BDT prize pool.",
            "Prizes credit within 24 hours of weekly leaderboard close with 5x rollover.",
        ],
        "is_active": True,
    },
    {
        "slug": "cricket-season-free-bet",
        "title": "Cricket Matchday Boost",
        "category": PromotionCategory.RELOAD,
        "badge": "SPORTS",
        "headline_amount": "৳2,500 Bonus Bet",
        "summary": "Place qualifying pre-match or live cricket wagers during featured BPL and international fixtures.",
        "wagering_requirement": "10x",
        "min_deposit_bdt": Decimal("1000.00"),
        "expires_at": datetime(2027, 2, 28, 23, 59, 59, tzinfo=timezone.utc),
        "terms": [
            "Minimum odds of 1.60 apply to qualifying sports wagers.",
            "Bonus bet credits upon settlement of the qualifying slip.",
            "10x rollover on bonus winnings within 7 days.",
        ],
        "is_active": True,
    },
    {
        "slug": "jili-pg-slots-drops",
        "title": "JILI & PG Soft Daily Drops",
        "category": PromotionCategory.TOURNAMENT,
        "badge": "DAILY",
        "headline_amount": "৳1,50,000 Daily",
        "summary": "Play Super Ace, Fortune Gems, or Mahjong Ways 2 for a chance at random daily prize drops.",
        "wagering_requirement": "1x",
        "min_deposit_bdt": Decimal("200.00"),
        "expires_at": datetime(2027, 1, 15, 23, 59, 59, tzinfo=timezone.utc),
        "terms": [
            "Any real-balance spin of ৳20 or more on featured JILI or PG Soft titles qualifies.",
            "Random drops credit directly to your bonus wallet with 1x playthrough.",
            "Drop outcomes are independent and never guaranteed.",
        ],
        "is_active": True,
    },
]

_CRASH_MULTIPLIERS = [
    "2.38", "7.48", "1.11", "3.05", "1.76",
    "22.60", "1.32", "4.30", "9.74", "1.09",
    "2.15", "1.89", "48.20", "1.54", "6.12",
    "2.67", "1.04", "14.85", "1.18", "3.42",
]


def build_seed_crash_rounds() -> list[dict[str, Any]]:
    base_time = datetime.now(timezone.utc) - timedelta(minutes=25)
    rounds: list[dict[str, Any]] = []
    for idx, mult in enumerate(_CRASH_MULTIPLIERS):
        round_num = 482901 + idx
        rounds.append(
            {
                "round_number": round_num,
                "multiplier": Decimal(mult),
                "provider_round_id": f"sa_aviator_rnd_{round_num}",
                "created_at": base_time + timedelta(seconds=idx * 45),
            }
        )
    return rounds


SEED_PAYMENT_CHANNELS: list[dict[str, Any]] = [
    {
        "method": "nagad",
        "label": "BN SEND MONEY - নগদ চ্যানেল",
        "account_number": "01800-000001",
        "account_type": "personal",
        "instruction_bn": "【APP NAGAD】-এ সফলভাবে পেমেন্ট করার পর, অনুগ্রহ করে সঠিক ট্রানজেকশন আইডি【TrxID】ইনপুট করতে ওয়েবসাইটে ফিরে আসুন, যাতে আপনার লেনদেনটি সঠিকভাবে এবং দ্রুততম সময়ে সম্পন্ন করা যায়!",
        "min_deposit_bdt": Decimal("100.00"),
        "max_deposit_bdt": Decimal("50000.00"),
        "is_active": True,
        "sort_order": 1,
    },
    {
        "method": "nagad",
        "label": "FAST SEND MONEY - নগদ চ্যানেল",
        "account_number": "01800-000002",
        "account_type": "personal",
        "instruction_bn": "【APP NAGAD】-এ Send Money সম্পন্ন করে আপনার প্রেরক নম্বর ও সঠিক TrxID দিন।",
        "min_deposit_bdt": Decimal("100.00"),
        "max_deposit_bdt": Decimal("50000.00"),
        "is_active": True,
        "sort_order": 2,
    },
    {
        "method": "nagad",
        "label": "APP SEND MONEY - নগদ চ্যানেল",
        "account_number": "01800-000003",
        "account_type": "merchant",
        "instruction_bn": "নগদ অ্যাপ থেকে পেমেন্ট করে সঠিক TrxID ও প্রেরক নম্বর সাবমিট করুন।",
        "min_deposit_bdt": Decimal("100.00"),
        "max_deposit_bdt": Decimal("50000.00"),
        "is_active": True,
        "sort_order": 3,
    },
    {
        "method": "bkash",
        "label": "BN SEND MONEY - বিকাশ চ্যানেল",
        "account_number": "01700-000001",
        "account_type": "personal",
        "instruction_bn": "【bKash APP】-এ সফলভাবে Send Money করার পর সঠিক ট্রানজেকশন আইডি【TrxID】ও প্রেরক নম্বর সাবমিট করুন।",
        "min_deposit_bdt": Decimal("100.00"),
        "max_deposit_bdt": Decimal("50000.00"),
        "is_active": True,
        "sort_order": 4,
    },
    {
        "method": "bkash",
        "label": "FAST SEND MONEY - বিকাশ চ্যানেল",
        "account_number": "01700-000002",
        "account_type": "personal",
        "instruction_bn": "এই নম্বরে Send Money করে নিচে আপনার bKash নম্বর ও TrxID সাবমিট করুন।",
        "min_deposit_bdt": Decimal("100.00"),
        "max_deposit_bdt": Decimal("50000.00"),
        "is_active": True,
        "sort_order": 5,
    },
    {
        "method": "bkash",
        "label": "APP SEND MONEY - বিকাশ চ্যানেল",
        "account_number": "01700-000003",
        "account_type": "agent",
        "instruction_bn": "বিকাশ অ্যাপ থেকে Cash Out/Send Money করে সঠিক TrxID দিন।",
        "min_deposit_bdt": Decimal("100.00"),
        "max_deposit_bdt": Decimal("50000.00"),
        "is_active": True,
        "sort_order": 6,
    },
]

SEED_SITE_NOTICES: list[dict[str, Any]] = [
    {
        "title": "BN911 প্ল্যাটফর্মে স্বাগতম — ১০০% ওয়েলকাম বোনাস!",
        "body": (
            "প্রথম ডিপোজিটে ৳২৫,০০০ পর্যন্ত ১০০% ওয়েলকাম ম্যাচ বোনাস (১৫x ওয়েজারিং) "
            "এবং স্বচ্ছ BDT সিমলেস ওয়ালেট সুবিধা উপভোগ করুন।"
        ),
        "image_url": "/assets/banners/welcome-bonus.svg",
        "badge": "জরুরি নোটিশ",
        "cta_label": "বোনাস দেখুন",
        "cta_href": "/promotions",
        "is_active": True,
        "sort_order": 1,
    },
    {
        "title": "দ্রুত bKash ও Nagad ডিপোজিট নির্দেশনা",
        "body": (
            "ওয়ালেট পেজে প্রদর্শিত অফিসিয়াল bKash বা Nagad নম্বরে Send Money করার পর "
            "আপনার প্রেরক নম্বর এবং সঠিক TrxID দিন। অ্যাডমিন যাচাইয়ের পর ব্যালেন্স যুক্ত হবে।"
        ),
        "image_url": None,
        "badge": "পেমেন্ট",
        "cta_label": "ডিপোজিট করুন",
        "cta_href": "/wallet?tab=deposit",
        "is_active": True,
        "sort_order": 2,
    },
    {
        "title": "রেফারেল ও VIP সারপ্রাইজ রিওয়ার্ড",
        "body": (
            "বন্ধুদের আমন্ত্রণ জানিয়ে আপনার রেফারেল প্রগ্রেস ট্র্যাক করুন এবং "
            "Bronze থেকে Diamond VIP টায়ারে সাপ্তাহিক ১২% পর্যন্ত ক্যাশব্যাক আনলক করুন।"
        ),
        "image_url": "/assets/banners/vip-cashback.svg",
        "badge": "বোনাস",
        "cta_label": "VIP ক্লাব দেখুন",
        "cta_href": "/vip",
        "is_active": True,
        "sort_order": 3,
    },
]

SEED_HERO_BANNERS: list[dict[str, Any]] = [
    {
        "title": "১০০% ওয়েলকাম ডিপোজিট ম্যাচ ৳২৫,০০০ পর্যন্ত",
        "subtitle": "স্লট ও ক্র্যাশ গেমে স্বচ্ছ ১৫x ওয়েজারিং — bKash ও Nagad-এ সহজ BDT ডিপোজিট।",
        "image_url": "/assets/banners/welcome-bonus.svg",
        "cta_href": "/promotions",
        "is_active": True,
        "sort_order": 1,
    },
    {
        "title": "Aviator লাইভ ক্র্যাশ অ্যারেনা",
        "subtitle": "রিয়েল-টাইম মাল্টিপ্লায়ার ও সার্ভার-ভেরিফাইড BDT সেটেলমেন্ট।",
        "image_url": "/assets/banners/aviator-crash.svg",
        "cta_href": "/crash",
        "is_active": True,
        "sort_order": 2,
    },
    {
        "title": "BN911 VIP ক্লাব ও সাপ্তাহিক ক্যাশব্যাক",
        "subtitle": "প্রতি সপ্তাহে ১২% পর্যন্ত ক্যাশব্যাক এবং অগ্রাধিকার উইথড্রয়াল সুবিধা।",
        "image_url": "/assets/banners/vip-cashback.svg",
        "cta_href": "/vip",
        "is_active": True,
        "sort_order": 3,
    },
]


async def seed_all(session: AsyncSession) -> dict[str, int]:
    """
    Idempotently seed core catalog, VIP tiers, promotions, crash rounds,
    and default admin-editable payment channels, notices, and hero banners.
    """
    bind = session.get_bind()
    is_postgres = bind is not None and bind.dialect.name == "postgresql"
    crash_rounds = build_seed_crash_rounds()

    if is_postgres:
        await session.execute(
            pg_insert(Game).values(SEED_GAMES).on_conflict_do_nothing(index_elements=["slug"])
        )
        await session.execute(
            pg_insert(VipTierConfig)
            .values(SEED_VIP_TIERS)
            .on_conflict_do_nothing(index_elements=["name"])
        )
        await session.execute(
            pg_insert(Promotion)
            .values(SEED_PROMOTIONS)
            .on_conflict_do_nothing(index_elements=["slug"])
        )
        await session.execute(
            pg_insert(CrashRound)
            .values(crash_rounds)
            .on_conflict_do_nothing(index_elements=["round_number"])
        )
    else:
        existing_game_slugs = set(
            (await session.execute(select(Game.slug))).scalars().all()
        )
        for item in SEED_GAMES:
            if item["slug"] not in existing_game_slugs:
                session.add(Game(**item))

        existing_tier_names = set(
            (await session.execute(select(VipTierConfig.name))).scalars().all()
        )
        for item in SEED_VIP_TIERS:
            if item["name"] not in existing_tier_names:
                session.add(VipTierConfig(**item))

        existing_promo_slugs = set(
            (await session.execute(select(Promotion.slug))).scalars().all()
        )
        for item in SEED_PROMOTIONS:
            if item["slug"] not in existing_promo_slugs:
                session.add(Promotion(**item))

        existing_rounds = set(
            (await session.execute(select(CrashRound.round_number))).scalars().all()
        )
        for item in crash_rounds:
            if item["round_number"] not in existing_rounds:
                session.add(CrashRound(**item))

    # Admin-managed CMS defaults: seed ONLY when table is completely empty
    channels_count = int(await session.scalar(select(func.count(PaymentChannel.id))) or 0)
    if channels_count == 0:
        for ch in SEED_PAYMENT_CHANNELS:
            session.add(PaymentChannel(**ch))

    notices_count = int(await session.scalar(select(func.count(SiteNotice.id))) or 0)
    if notices_count == 0:
        for notice in SEED_SITE_NOTICES:
            session.add(SiteNotice(**notice))

    banners_count = int(await session.scalar(select(func.count(HeroBanner.id))) or 0)
    if banners_count == 0:
        for banner in SEED_HERO_BANNERS:
            session.add(HeroBanner(**banner))

    await session.commit()

    return {
        "games": len(SEED_GAMES),
        "vip_tiers": len(SEED_VIP_TIERS),
        "promotions": len(SEED_PROMOTIONS),
        "crash_rounds": len(crash_rounds),
        "payment_channels": len(SEED_PAYMENT_CHANNELS) if channels_count == 0 else channels_count,
        "site_notices": len(SEED_SITE_NOTICES) if notices_count == 0 else notices_count,
        "hero_banners": len(SEED_HERO_BANNERS) if banners_count == 0 else banners_count,
    }


seed_database = seed_all


async def _main() -> None:
    async with AsyncSessionLocal() as session:
        counts = await seed_all(session)
        print(f"BN911 seed complete (idempotent): {counts}")


if __name__ == "__main__":
    asyncio.run(_main())
