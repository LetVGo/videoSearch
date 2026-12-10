from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from videosearch.schemas.domain import RawVideoCandidate

# Category engagement baselines (weighted engagement units needed for solid A-tier saturation)
CATEGORY_ENGAGEMENT_BASELINES: dict[str, float] = {
    "finance_microloan": 4500.0,     # Narrow high-ticket vertical
    "ai_knowledge_tool": 6000.0,
    "ecommerce_product": 12000.0,
    "playable_game": 10000.0,
    "short_drama": 30000.0,          # Broad mass entertainment vertical
    "general_viral": 35000.0,
}


@dataclass
class ViralScoreResult:
    scoring_track: str  # organic_track | ad_longevity_track
    viral_tier: str     # S | A | B | C
    viral_score: float  # 0.0 ~ 100.0
    breakout_ratio: Optional[float] = None
    weighted_engagement_rate: Optional[float] = None
    daily_velocity_score: Optional[float] = None
    ad_longevity_score: Optional[float] = None
    watch_72h_recommended: bool = False
    reasons: list[str] = field(default_factory=list)


def compute_weighted_engagement(
    likes: Optional[int],
    comments: Optional[int],
    favorites: Optional[int],
    shares: Optional[int],
) -> float:
    """Weighted deep engagement: Favorites (3x) and Shares (4x) signal high utility / virality."""
    return (
        float(likes or 0)
        + 2.5 * float(comments or 0)
        + 3.0 * float(favorites or 0)
        + 4.0 * float(shares or 0)
    )


def _tier_from_score(score: float) -> str:
    if score >= 82.0:
        return "S"
    if score >= 66.0:
        return "A"
    if score >= 48.0:
        return "B"
    return "C"


def score_candidate(
    candidate: RawVideoCandidate,
    vertical_category: str = "general_viral",
    now: Optional[datetime] = None,
) -> ViralScoreResult:
    """Dual-track normalized viral evaluation (0-100 score + S/A/B/C tier)."""
    now = now or datetime.now(timezone.utc)

    # Decide track: pure ad library candidates without organic likes use Ad Longevity Track
    has_organic_signals = any(
        x is not None and x > 0 for x in (candidate.views, candidate.likes, candidate.favorites)
    )
    is_pure_ad = (
        candidate.traffic_type == "paid_ad"
        and not has_organic_signals
        and (candidate.active_ad_days is not None or candidate.ad_variant_count is not None or candidate.platform_cvr_tier)
    )

    if is_pure_ad:
        return _score_ad_track(candidate)
    return _score_organic_track(candidate, vertical_category, now)


def _score_ad_track(candidate: RawVideoCandidate) -> ViralScoreResult:
    reasons: list[str] = []
    days = candidate.active_ad_days or 0
    variants = candidate.ad_variant_count or 1
    tier_tag = (candidate.platform_cvr_tier or "").lower()

    # 1. Longevity component (45 pts max): >=30d -> 45, >=14d -> 36, >=7d -> 25, <3d -> 8
    if days >= 30:
        longevity_pts = 45.0
        reasons.append(f"长青买量存活 {days} 天 (≥30天常青树)")
    elif days >= 14:
        longevity_pts = 34.0 + (days - 14) * (11.0 / 16.0)
        reasons.append(f"稳定放量在投 {days} 天 (≥14天正向ROI信号)")
    elif days >= 7:
        longevity_pts = 22.0 + (days - 7) * (12.0 / 7.0)
        reasons.append(f"通过冷启动测试期 ({days} 天)")
    else:
        longevity_pts = max(5.0, days * 3.0)

    # 2. Variant duplication component (30 pts max)
    if variants >= 15:
        variant_pts = 30.0
        reasons.append(f"同素材多计划裂变 {variants} 组 (强放量复制)")
    elif variants >= 5:
        variant_pts = 18.0 + (variants - 5) * 1.2
        reasons.append(f"多广告组复用 {variants} 组")
    else:
        variant_pts = min(15.0, variants * 4.0)

    # 3. Official platform CTR/CVR tier tag or disclosed CVR (25 pts max)
    perf_pts = 10.0  # neutral baseline when platform hides tier
    if candidate.disclosed_cvr and candidate.disclosed_cvr >= 2.0:
        perf_pts = 25.0
        reasons.append(f"官方披露高转化率 {candidate.disclosed_cvr:.1f}%")
    elif any(k in tier_tag for k in ("top 5%", "top 10%", "high", "高转化", "精选")):
        perf_pts = 25.0
        reasons.append(f"命中官方效果高分位 ({candidate.platform_cvr_tier})")
    elif "top 20%" in tier_tag:
        perf_pts = 19.0
        reasons.append(f"官方效果前20% ({candidate.platform_cvr_tier})")

    total = round(min(100.0, longevity_pts + variant_pts + perf_pts), 1)
    return ViralScoreResult(
        scoring_track="ad_longevity_track",
        viral_tier=_tier_from_score(total),
        viral_score=total,
        ad_longevity_score=round(longevity_pts, 1),
        reasons=reasons,
    )


def _score_organic_track(
    candidate: RawVideoCandidate,
    vertical_category: str,
    now: datetime,
) -> ViralScoreResult:
    reasons: list[str] = []
    likes = float(candidate.likes or 0)
    favorites = float(candidate.favorites or 0)
    views = float(candidate.views or 0)

    ew = compute_weighted_engagement(
        candidate.likes, candidate.comments, candidate.favorites, candidate.shares
    )
    effective_views = views if views > 0 else (15.0 * ew)

    # 1. Follower Breakout Ratio (35 pts max)
    followers = max(float(candidate.follower_count or 0), 1000.0)
    if candidate.follower_count:
        breakout_ratio = effective_views / followers
    else:
        # When follower count isn't exposed in list view, normalize against category median reach
        cat_base = CATEGORY_ENGAGEMENT_BASELINES.get(vertical_category, 20000.0) * 10.0
        breakout_ratio = (effective_views / cat_base) * 8.0

    # Log-scaled saturation: ratio 1x -> ~10pts, 5x -> ~22pts, 20x -> ~32pts, 40x+ -> 35pts
    breakout_pts = min(35.0, max(0.0, 9.5 * math.log1p(breakout_ratio)))
    if candidate.follower_count and breakout_ratio >= 15.0:
        reasons.append(f"低粉强破圈 {breakout_ratio:.1f}x 粉丝量")
    elif candidate.follower_count and breakout_ratio >= 5.0:
        reasons.append(f"跨粉层突破 {breakout_ratio:.1f}x")

    # 2. Time-Decay Daily Velocity (25 pts max)
    hours_since = 72.0  # default 3-day window when timestamp omitted
    if candidate.published_at:
        pub = candidate.published_at
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=timezone.utc)
        hours_since = max(1.0, (now - pub).total_seconds() / 3600.0)

    daily_velocity = ew / math.pow(hours_since / 24.0 + 1.0, 0.85)
    cat_baseline = CATEGORY_ENGAGEMENT_BASELINES.get(vertical_category, 20000.0)
    vel_norm = daily_velocity / max(500.0, cat_baseline * 0.25)
    velocity_pts = min(25.0, max(0.0, 9.0 * math.log1p(vel_norm * 2.5)))
    if vel_norm >= 1.8:
        reasons.append(f"近期高涨速爆发 (日均加权互动 {daily_velocity:,.0f})")

    # 3. Deep Engagement Structure Quality (25 pts max)
    engage_rate: float
    if views > 0:
        engage_rate = ew / views
        # 3% weighted engagement -> ~14pts, 8%+ -> ~23-25pts
        engage_pts = min(25.0, (engage_rate / 0.09) * 25.0)
        if engage_rate >= 0.07:
            reasons.append(f"高深度互动播放比 ({engage_rate * 100:.1f}%)")
    else:
        fav_like_ratio = (favorites / likes) if likes > 0 else 0.0
        engage_rate = fav_like_ratio
        engage_pts = min(25.0, 10.0 + fav_like_ratio * 45.0)
        if fav_like_ratio >= 0.25:
            reasons.append(f"高藏赞比 {fav_like_ratio * 100:.0f}% (强实用/转化收藏意图)")

    # 4. Category Volume Percentile Baseline (15 pts max)
    vol_ratio = ew / cat_baseline
    cat_pts = min(15.0, max(0.0, 7.5 * math.log1p(vol_ratio * 2.2)))
    if vol_ratio >= 1.0:
        reasons.append(f"超越赛道爆款基线 ({ew:,.0f} 加权互动)")

    # Bonus if also backed by active paid ad longevity (native spark ad)
    ad_bonus = 0.0
    if candidate.active_ad_days and candidate.active_ad_days >= 7:
        ad_bonus = min(8.0, candidate.active_ad_days * 0.4)
        reasons.append(f"兼具商业长投存活 {candidate.active_ad_days} 天")

    total = round(min(100.0, breakout_pts + velocity_pts + engage_pts + cat_pts + ad_bonus), 1)
    tier = _tier_from_score(total)
    watch_72h = (hours_since <= 72.0) and (tier in ("B", "A", "S"))

    if not reasons and tier in ("B", "A", "S"):
        reasons.append(f"综合互动与赛道水位达 {tier} 级标准")

    return ViralScoreResult(
        scoring_track="organic_track",
        viral_tier=tier,
        viral_score=total,
        breakout_ratio=round(breakout_ratio, 2),
        weighted_engagement_rate=round(engage_rate, 4),
        daily_velocity_score=round(daily_velocity, 1),
        watch_72h_recommended=watch_72h,
        reasons=reasons,
    )
