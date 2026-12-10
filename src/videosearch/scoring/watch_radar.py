from __future__ import annotations

import re
from typing import Any, Optional

import httpx
from sqlmodel import Session, select

from videosearch.connectors.sources import BilibiliPublicConnector, YtDlpUniversalConnector
from videosearch.db.models import Creator, Video, VideoMetricSnapshot, ViralEvaluation, utc_now
from videosearch.schemas.domain import RawVideoCandidate
from videosearch.scoring.viral_engine import compute_weighted_engagement, score_candidate


def refresh_watch_72h_queue(
    session: Session,
    video_ids: Optional[list[int]] = None,
) -> list[dict[str, Any]]:
    """Re-poll latest metrics for 72h dark-horse watch videos, append a time-series snapshot,
    compute real hourly engagement velocity slope (`dE_w / dt`), and update ViralEvaluation.
    """
    if video_ids:
        videos = list(session.exec(select(Video).where(Video.id.in_(video_ids))).all())
    else:
        videos = list(session.exec(select(Video).where(Video.watch_72h_active == True)).all())  # noqa: E712
        if not videos:
            # Fallback: inspect the 5 most recently collected organic videos
            videos = list(
                session.exec(
                    select(Video)
                    .where(Video.traffic_type == "organic_viral")
                    .order_by(Video.collected_at.desc())
                    .limit(5)
                ).all()
            )

    results: list[dict[str, Any]] = []
    for v in videos:
        fresh_cand = _refetch_live_candidate(v)
        prev_snaps = list(
            session.exec(
                select(VideoMetricSnapshot)
                .where(VideoMetricSnapshot.video_id == v.id)
                .order_by(VideoMetricSnapshot.captured_at.asc())
            ).all()
        )
        old_views = v.latest_views or 0
        old_ew = compute_weighted_engagement(
            v.latest_likes, v.latest_comments, v.latest_favorites, v.latest_shares
        )

        refreshed_live = False
        if fresh_cand:
            refreshed_live = True
            if fresh_cand.views is not None:
                v.latest_views = fresh_cand.views
            if fresh_cand.likes is not None:
                v.latest_likes = fresh_cand.likes
            if fresh_cand.favorites is not None:
                v.latest_favorites = fresh_cand.favorites
            if fresh_cand.comments is not None:
                v.latest_comments = fresh_cand.comments
            if fresh_cand.shares is not None:
                v.latest_shares = fresh_cand.shares
            session.add(v)

            new_snap = VideoMetricSnapshot(
                video_id=v.id,
                views=v.latest_views,
                likes=v.latest_likes,
                favorites=v.latest_favorites,
                comments=v.latest_comments,
                shares=v.latest_shares,
                active_ad_days=v.active_ad_days,
                ad_variant_count=v.ad_variant_count,
            )
            session.add(new_snap)
            session.flush()
            prev_snaps.append(new_snap)

            # Re-score with fresh metrics
            creator = session.get(Creator, v.creator_id) if v.creator_id else None
            fresh_cand.follower_count = fresh_cand.follower_count or (creator.follower_count if creator else None)
            fresh_cand.traffic_type = v.traffic_type
            v_score = score_candidate(fresh_cand, vertical_category=v.vertical_category)
            ev = session.exec(select(ViralEvaluation).where(ViralEvaluation.video_id == v.id)).first()
            if ev:
                ev.viral_tier = v_score.viral_tier
                ev.viral_score = v_score.viral_score
                ev.daily_velocity_score = v_score.daily_velocity_score
                ev.evaluated_at = utc_now()
                session.add(ev)

        new_views = v.latest_views or 0
        new_ew = compute_weighted_engagement(
            v.latest_likes, v.latest_comments, v.latest_favorites, v.latest_shares
        )

        # Calculate hourly velocity slope between oldest & newest snapshot
        ew_per_hour = 0.0
        views_per_hour = 0.0
        if len(prev_snaps) >= 2:
            s0, s1 = prev_snaps[0], prev_snaps[-1]
            dt_hours = max(0.05, (s1.captured_at - s0.captured_at).total_seconds() / 3600.0)
            ew0 = compute_weighted_engagement(s0.likes, s0.comments, s0.favorites, s0.shares)
            ew1 = compute_weighted_engagement(s1.likes, s1.comments, s1.favorites, s1.shares)
            ew_per_hour = round((ew1 - ew0) / dt_hours, 2)
            views_per_hour = round(((s1.views or 0) - (s0.views or 0)) / dt_hours, 2)

        ev_now = session.exec(select(ViralEvaluation).where(ViralEvaluation.video_id == v.id)).first()
        results.append(
            {
                "video_id": v.id,
                "title": v.title,
                "platform": v.platform,
                "refreshed_live": refreshed_live,
                "snapshots_count": len(prev_snaps),
                "views_before": old_views,
                "views_now": new_views,
                "delta_views": new_views - old_views,
                "delta_weighted_engagement": round(new_ew - old_ew, 1),
                "views_per_hour_slope": views_per_hour,
                "ew_per_hour_slope": ew_per_hour,
                "viral_tier": ev_now.viral_tier if ev_now else "C",
                "viral_score": ev_now.viral_score if ev_now else 0.0,
            }
        )

    session.commit()
    results.sort(key=lambda r: (r["ew_per_hour_slope"], r["viral_score"]), reverse=True)
    return results


def _refetch_live_candidate(video: Video) -> Optional[RawVideoCandidate]:
    if video.platform == "bilibili" or "bilibili.com/video/BV" in (video.source_url or ""):
        m = re.search(r"(BV[0-9A-Za-z]{10})", f"{video.platform_video_id} {video.source_url}")
        if m:
            try:
                conn = BilibiliPublicConnector()
                with httpx.Client(
                    timeout=12.0,
                    follow_redirects=True,
                    headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/"},
                ) as client:
                    return conn._enrich_bvid_detail(client, m.group(1), {}, seed_category=video.vertical_category)
            except Exception:
                return None
    if (video.source_url or "").startswith(("http://", "https://")) and video.platform in ("youtube", "tiktok"):
        try:
            return YtDlpUniversalConnector().fetch_single_url(video.source_url, seed_category=video.vertical_category)
        except Exception:
            return None
    return None
