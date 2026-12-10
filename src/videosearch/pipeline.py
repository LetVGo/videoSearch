from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from videosearch.agents.analyst import (
    build_baseline_analysis_payload,
    commit_analysis_to_db,
    try_call_external_vlm,
)
from videosearch.config import settings
from videosearch.db.models import (
    CollectionJob,
    Creator,
    Video,
    VideoAsset,
    VideoMetricSnapshot,
    ViralEvaluation,
    utc_now,
)
from videosearch.db.session import sync_video_fts
from videosearch.grounding.entity_resolver import (
    ground_app_entity,
    ground_physical_product_from_url,
)
from videosearch.media.asr import AsrResult, transcribe_video_best_effort
from videosearch.media.audio_pacing import analyze_opening_audio_peak_db
from videosearch.media.downloader import download_video
from videosearch.media.keyframes import extract_keyframe_bundle
from videosearch.media.probe import probe_video
from videosearch.media.qr_scanner import QrScanSummary, scan_frames_for_qr_and_sun_codes
from videosearch.schemas.domain import RawVideoCandidate
from videosearch.scoring.classifier import classify_candidate
from videosearch.scoring.viral_engine import score_candidate

TIER_RANK = {"S": 4, "A": 3, "B": 2, "C": 1}

KNOWN_FINANCE_APPS = [
    ("度小满", "度小满金融", "cn"),
    ("有钱花", "度小满金融", "cn"),
    ("奇富借条", "奇富借条", "cn"),
    ("360借条", "奇富借条", "cn"),
    ("招联好期贷", "招联好期贷", "cn"),
    ("安逸花", "安逸花", "cn"),
    ("分期乐", "分期乐", "cn"),
    ("拍拍贷", "拍拍贷借款", "cn"),
    ("earnin", "EarnIn", "us"),
    ("brigit", "Brigit", "us"),
    ("dave", "Dave: Fast Cash & Banking", "us"),
    ("cash app", "Cash App", "us"),
]

KNOWN_DRAMA_PLATFORMS = [
    ("reelshort", "ReelShort", "us"),
    ("dramabox", "DramaBox", "us"),
    ("shortmax", "ShortMax", "us"),
    ("goodshort", "GoodShort", "us"),
    ("红果", "红果免费短剧", "cn"),
    ("河马剧场", "河马剧场", "cn"),
    ("点众", "河马剧场", "cn"),
    ("喜番", "喜番免费短剧", "cn"),
]


@dataclass
class HarvestedMediaOutcome:
    contact_sheet_path: Optional[Path] = None
    local_video_path: Optional[Path] = None
    asr_result: Optional[AsrResult] = None
    qr_summary: Optional[QrScanSummary] = None


@dataclass
class PipelineRunSummary:
    job_id: str
    discovered_count: int = 0
    viral_passed_count: int = 0
    harvested_video_ids: list[int] = field(default_factory=list)
    skipped_low_tier_count: int = 0


def run_funnel_ingestion(
    session: Session,
    candidates: list[RawVideoCandidate],
    query_prompt: str = "manual_ingest",
    min_viral_tier: str = "B",
    download_media: bool = True,
    max_harvest: int = 10,
) -> PipelineRunSummary:
    """Execute 3-Stage Funnel: Discovery -> Viral Gate -> Deep Media Harvest + Auto Entity Grounding."""
    min_rank = TIER_RANK.get(min_viral_tier.upper(), 2)

    job = CollectionJob(
        query_prompt=query_prompt,
        status="running",
        discovered_count=len(candidates),
    )
    session.add(job)
    session.commit()
    session.refresh(job)

    summary = PipelineRunSummary(job_id=job.id, discovered_count=len(candidates))

    # Stage 1 & Stage 2: Score all candidates first, sort descending by viral_score
    scored_pairs = []
    for cand in candidates:
        traffic_type, v_cat, sub_cat = classify_candidate(cand)
        v_score = score_candidate(cand, vertical_category=v_cat)
        scored_pairs.append((cand, traffic_type, v_cat, sub_cat, v_score))

    scored_pairs.sort(key=lambda x: x[4].viral_score, reverse=True)

    for cand, traffic_type, v_cat, sub_cat, v_score in scored_pairs:
        if TIER_RANK.get(v_score.viral_tier, 1) < min_rank:
            summary.skipped_low_tier_count += 1
            continue
        if summary.viral_passed_count >= max_harvest:
            break

        summary.viral_passed_count += 1
        video = _upsert_creator_and_video(session, cand, traffic_type, v_cat, sub_cat, v_score, job.id)

        # Stage 3: Deep Media Harvest (Download + FFprobe + Keyframes + QR/SunCode + ASR + Audio Peak)
        media_outcome = HarvestedMediaOutcome()
        if download_media:
            media_outcome = _harvest_video_media(session, video, cand)

        # Multimodal Analysis (External VLM if key configured, else baseline enriched with ASR + QR)
        existing_analysis = video.id and session.get(Video, video.id)
        if existing_analysis:
            vlm_payload = try_call_external_vlm(
                video,
                media_outcome.contact_sheet_path,
                asr_result=media_outcome.asr_result,
            )
            if vlm_payload:
                if media_outcome.asr_result and not vlm_payload.transcript_full_text:
                    vlm_payload.transcript_full_text = media_outcome.asr_result.full_text
                    vlm_payload.speech_wpm_override = media_outcome.asr_result.speech_wpm
                if media_outcome.qr_summary and not vlm_payload.extracted_qr_urls:
                    vlm_payload.extracted_qr_urls = list(media_outcome.qr_summary.qr_urls)
                commit_analysis_to_db(session, video, vlm_payload, model_name=settings.vlm_model)
            else:
                baseline_payload = build_baseline_analysis_payload(
                    video,
                    asr_result=media_outcome.asr_result,
                    qr_summary=media_outcome.qr_summary,
                )
                model_tag = (
                    f"baseline+{media_outcome.asr_result.source}"
                    if media_outcome.asr_result
                    else "deterministic-baseline"
                )
                commit_analysis_to_db(session, video, baseline_payload, model_name=model_tag)

        # Auto Entity Grounding (uses landing_page_url OR decoded QR URL OR spoken ASR keywords)
        auto_ground_video(session, video, cand, media_outcome=media_outcome)
        sync_video_fts(session, video.id)
        session.commit()

        summary.harvested_video_ids.append(video.id)

    # Post-ingestion closed-loop media & 3-view integrity verification + self-healing
    from videosearch.media.validator import audit_and_heal_database_assets
    audit_and_heal_database_assets(session, auto_fix=True)

    job.viral_passed_count = summary.viral_passed_count
    job.analyzed_count = len(summary.harvested_video_ids)
    job.status = "completed"
    job.completed_at = utc_now()
    session.add(job)
    session.commit()

    if summary.harvested_video_ids:
        from videosearch.agents.synthesizer import synthesize_viral_insights

        synthesize_viral_insights(session, job_id=job.id, min_tier="C")

    return summary


def _upsert_creator_and_video(
    session: Session,
    cand: RawVideoCandidate,
    traffic_type: str,
    v_cat: str,
    sub_cat: Optional[str],
    v_score,
    job_id: str,
) -> Video:
    creator = session.exec(
        select(Creator).where(
            Creator.platform == cand.platform,
            Creator.platform_creator_id == cand.creator_id,
        )
    ).first()
    if not creator:
        creator = Creator(
            platform=cand.platform,
            platform_creator_id=cand.creator_id,
            handle_or_name=cand.creator_name,
            avatar_url=cand.creator_avatar_url,
            profile_url=cand.creator_profile_url,
            bio_official_site_url=cand.creator_bio_url,
            storefront_url=cand.creator_storefront_url,
            follower_count=cand.follower_count,
        )
        session.add(creator)
        session.flush()
    else:
        if cand.follower_count:
            creator.follower_count = cand.follower_count
        if cand.creator_profile_url:
            creator.profile_url = cand.creator_profile_url
        if cand.creator_bio_url:
            creator.bio_official_site_url = cand.creator_bio_url
        if cand.creator_storefront_url:
            creator.storefront_url = cand.creator_storefront_url
        creator.updated_at = utc_now()
        session.add(creator)

    video = session.exec(
        select(Video).where(Video.dedup_key == cand.dedup_key)
    ).first()

    title = cand.title.strip() if cand.title else ""
    is_gen = False
    if not title:
        title = f"{cand.creator_name} · {v_cat} 爆款样本（自拟）"
        is_gen = True

    if not video:
        video = Video(
            dedup_key=cand.dedup_key,
            platform=cand.platform,
            platform_video_id=cand.platform_video_id,
            creator_id=creator.id,
            last_job_id=job_id,
            source_url=cand.source_url,
            landing_page_url=cand.landing_page_url,
            pinned_comment_url=cand.pinned_comment_url,
            title=title,
            is_title_generated=is_gen,
            description=cand.description,
            traffic_type=traffic_type,
            vertical_category=v_cat,
            sub_category=sub_cat,
            duration_sec=cand.duration_sec,
            bgm_music_id=cand.bgm_music_id,
            bgm_title=cand.bgm_title,
            cover_image_url=cand.cover_image_url,
            latest_views=cand.views,
            latest_likes=cand.likes,
            latest_favorites=cand.favorites,
            latest_comments=cand.comments,
            latest_shares=cand.shares,
            impressions_range=cand.impressions_range,
            active_ad_days=cand.active_ad_days,
            ad_variant_count=cand.ad_variant_count,
            disclosed_cvr=cand.disclosed_cvr,
            platform_cvr_tier=cand.platform_cvr_tier,
            watch_72h_active=v_score.watch_72h_recommended,
            published_at=cand.published_at,
        )
        session.add(video)
        session.flush()
    else:
        video.last_job_id = job_id
        video.latest_views = cand.views if cand.views is not None else video.latest_views
        video.latest_likes = cand.likes if cand.likes is not None else video.latest_likes
        video.latest_favorites = cand.favorites if cand.favorites is not None else video.latest_favorites
        video.latest_comments = cand.comments if cand.comments is not None else video.latest_comments
        video.latest_shares = cand.shares if cand.shares is not None else video.latest_shares
        video.active_ad_days = cand.active_ad_days if cand.active_ad_days is not None else video.active_ad_days
        session.add(video)

    # Always append time-series metric snapshot for 72h velocity tracking
    session.add(
        VideoMetricSnapshot(
            video_id=video.id,
            views=cand.views,
            likes=cand.likes,
            favorites=cand.favorites,
            comments=cand.comments,
            shares=cand.shares,
            active_ad_days=cand.active_ad_days,
            ad_variant_count=cand.ad_variant_count,
        )
    )

    eval_row = session.exec(
        select(ViralEvaluation).where(ViralEvaluation.video_id == video.id)
    ).first()
    if not eval_row:
        eval_row = ViralEvaluation(video_id=video.id)
    eval_row.scoring_track = v_score.scoring_track
    eval_row.viral_tier = v_score.viral_tier
    eval_row.viral_score = v_score.viral_score
    eval_row.breakout_ratio = v_score.breakout_ratio
    eval_row.weighted_engagement_rate = v_score.weighted_engagement_rate
    eval_row.daily_velocity_score = v_score.daily_velocity_score
    eval_row.ad_longevity_score = v_score.ad_longevity_score
    eval_row.matched_reasons_json = json.dumps(v_score.reasons, ensure_ascii=False)
    eval_row.evaluated_at = utc_now()
    session.add(eval_row)
    session.commit()
    session.refresh(video)
    return video


def _harvest_video_media(
    session: Session,
    video: Video,
    cand: RawVideoCandidate,
) -> HarvestedMediaOutcome:
    media_url = cand.download_url or cand.source_url
    dl = download_video(media_url, video.dedup_key, referer=cand.source_url)
    if not dl:
        return HarvestedMediaOutcome()

    video.local_video_rel_path = dl.rel_path
    video.file_sha256 = dl.sha256

    meta = probe_video(dl.local_path)
    if meta:
        if meta.duration_sec > 0:
            video.duration_sec = meta.duration_sec
        video.resolution = meta.resolution
        if meta.aigc_metadata_tag:
            video.ai_disclosure = f"AI（{meta.aigc_metadata_tag}）"

    peak_db = analyze_opening_audio_peak_db(dl.local_path)
    if peak_db is not None:
        video.opening_audio_peak_db = peak_db

    bundle = extract_keyframe_bundle(
        dl.local_path,
        video.dedup_key,
        duration_sec=video.duration_sec or 15.0,
    )
    video.cuts_first_3s = bundle.cuts_first_3s
    video.avg_shot_len_sec = bundle.avg_shot_len_sec
    session.add(video)

    # Clear old frame assets if re-harvesting
    old_frames = session.exec(
        select(VideoAsset).where(
            VideoAsset.video_id == video.id,
            VideoAsset.asset_type.in_(["video_keyframe", "contact_sheet"]),
        )
    ).all()
    for ofr in old_frames:
        session.delete(ofr)

    if bundle.contact_sheet_rel_path and bundle.contact_sheet_path:
        session.add(
            VideoAsset(
                video_id=video.id,
                asset_type="contact_sheet",
                asset_slot="contact_sheet",
                provenance="video_lossless_frame",
                timestamp_sec=0.0,
                angle_or_ui_note="带秒数编号全片关键帧拼图",
                local_rel_path=bundle.contact_sheet_rel_path,
            )
        )

    for fr in bundle.frames:
        session.add(
            VideoAsset(
                video_id=video.id,
                asset_type="video_keyframe",
                asset_slot="hook_frame" if fr.role == "hook_frame" else "in_video_ui",
                provenance="video_lossless_frame",
                width_px=fr.width,
                height_px=fr.height,
                timestamp_sec=fr.timestamp_sec,
                sharpness_score=fr.sharpness,
                angle_or_ui_note=f"视频原帧 @ {fr.timestamp_sec:.1f}s ({fr.width}x{fr.height})",
                local_rel_path=fr.rel_path,
            )
        )

    qr_summary = scan_frames_for_qr_and_sun_codes([fr.local_path for fr in bundle.frames])
    asr_result = transcribe_video_best_effort(
        dl.local_path,
        source_url=video.source_url,
        platform=video.platform,
        enable_offline_asr=True,
    )

    session.commit()
    return HarvestedMediaOutcome(
        contact_sheet_path=bundle.contact_sheet_path,
        local_video_path=dl.local_path,
        asr_result=asr_result,
        qr_summary=qr_summary,
    )


def auto_ground_video(
    session: Session,
    video: Video,
    cand: RawVideoCandidate,
    media_outcome: Optional[HarvestedMediaOutcome] = None,
) -> None:
    """Automatically resolve promoted App / Short Drama / Physical Product SKU when clear clues exist."""
    if video.promoted_entity_id:
        return

    qr_url = (
        media_outcome.qr_summary.qr_urls[0]
        if (media_outcome and media_outcome.qr_summary and media_outcome.qr_summary.qr_urls)
        else None
    )

    # 1. Explicit landing page / pinned comment / creator storefront / bio site / decoded video QR URL
    target_web_url = (
        cand.landing_page_url
        or cand.pinned_comment_url
        or cand.creator_storefront_url
        or cand.creator_bio_url
        or qr_url
    )
    if target_web_url and video.vertical_category in ("ecommerce_product", "general_viral", "finance_microloan"):
        note_src = "画面二维码解码直达" if (qr_url and target_web_url == qr_url) else "直链/主页穿透"
        ent = ground_physical_product_from_url(
            session,
            video,
            target_web_url,
            evidence_note=f"{note_src}: {target_web_url}",
        )
        if ent:
            return

    asr_blob = (media_outcome.asr_result.full_text if (media_outcome and media_outcome.asr_result) else "") or ""
    blob = f"{video.title} {video.description or ''} {cand.creator_name} {asr_blob}".lower()

    # 2. Finance Microloan App matching -> Apple App Store 1024px Icon + Official Internal UI Screenshots
    if video.vertical_category == "finance_microloan":
        for kw, app_term, country in KNOWN_FINANCE_APPS:
            if kw in blob:
                ground_app_entity(
                    session,
                    video,
                    app_term,
                    country=country,
                    evidence_note=f"标题/文案命中持牌信贷产品词『{kw}』",
                )
                return

    # 3. Short Drama Series & Carrier Platform matching
    if video.vertical_category == "short_drama":
        drama_title_match = re.search(r"《([^》]{2,36})》", f"{video.title} {video.description or ''}")
        extracted_drama_name = drama_title_match.group(1) if drama_title_match else None
        for kw, app_term, country in KNOWN_DRAMA_PLATFORMS:
            if kw in blob:
                ground_app_entity(
                    session,
                    video,
                    app_term,
                    country=country,
                    evidence_note=f"命中短剧承载剧场/平台『{app_term}』",
                    is_short_drama_carrier=True,
                    drama_title_override=extracted_drama_name or f"{app_term} 热投剧集: {video.title[:28]}",
                )
                return
        # Default domestic short drama carrier fallback when drama title bookmarked
        if extracted_drama_name:
            ground_app_entity(
                session,
                video,
                "红果免费短剧",
                country="cn",
                evidence_note=f"提取原剧名《{extracted_drama_name}》并关联主流免费短剧播放端",
                is_short_drama_carrier=True,
                drama_title_override=f"《{extracted_drama_name}》",
            )
