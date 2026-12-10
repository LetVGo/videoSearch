from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import httpx
from sqlalchemy.orm import Session

from videosearch.connectors.opencli_and_ads import (
    MetaAdLibraryConnector,
    OpenCLISocialConnector,
    TikTokTopAdsConnector,
)
from videosearch.connectors.sources import BilibiliPublicConnector, YtDlpUniversalConnector
from videosearch.core.config import settings
from videosearch.core.database import utc_now
from videosearch.core.deps import session_scope
from videosearch.entities.entity import Creator
from videosearch.entities.job import CollectionJob
from videosearch.entities.video import Video, VideoAsset, VideoMetricSnapshot, ViralEvaluation
from videosearch.media.asr import AsrResult, transcribe_video_best_effort
from videosearch.media.audio_pacing import analyze_opening_audio_peak_db
from videosearch.media.downloader import download_video
from videosearch.media.keyframes import extract_keyframe_bundle
from videosearch.media.ocr_scanner import VideoOcrSummary, run_ocr_on_keyframes
from videosearch.media.probe import probe_video
from videosearch.media.qr_scanner import QrScanSummary, scan_frames_for_qr_and_sun_codes
from videosearch.repositories.entity_repo import creator_repo, video_asset_repo
from videosearch.repositories.job_repo import job_repo
from videosearch.repositories.video_repo import video_repo, video_snapshot_repo, viral_eval_repo
from videosearch.schemas.domain import RawVideoCandidate
from videosearch.scoring.classifier import classify_candidate
from videosearch.scoring.viral_engine import score_candidate
from videosearch.services.analysis.service import (
    TIER_RANK,
    build_baseline_analysis_payload,
    commit_analysis_to_db,
    discover_with_adaptive_replenish,
    sync_video_fts,
    synthesize_viral_insights,
    try_call_external_vlm,
)
from videosearch.services.collection.event_stream import job_event_broker
from videosearch.services.grounding.service import (
    ground_app_entity,
    ground_physical_product_from_url,
)
from videosearch.services.media_health.service import audit_and_heal_database_assets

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
    ocr_summary: Optional[VideoOcrSummary] = None


@dataclass
class PipelineRunSummary:
    job_id: str
    discovered_count: int = 0
    viral_passed_count: int = 0
    harvested_video_ids: list[int] = field(default_factory=list)
    skipped_low_tier_count: int = 0


def create_pending_job(
    db: Session,
    query_prompt: str,
    categories: list[str] | None = None,
    connectors: list[str] | None = None,
) -> CollectionJob:
    job = CollectionJob(
        query_prompt=query_prompt,
        target_categories_json=json.dumps(categories or [], ensure_ascii=False),
        connectors_json=json.dumps(connectors or [], ensure_ascii=False),
        status="pending",
        progress_stage="queued",
        events_log_json="[]",
    )
    job_repo.add(db, job)
    db.commit()
    return job


def _record_job_event(
    db: Session,
    job: CollectionJob,
    event_type: str,
    stage: str,
    message: str,
    extra: dict[str, Any] | None = None,
) -> None:
    ev = job_event_broker.publish(job.id, event_type, stage, message, extra=extra)
    logs = json.loads(job.events_log_json or "[]")
    logs.append(ev)
    job.progress_stage = stage
    job.events_log_json = json.dumps(logs[-40:], ensure_ascii=False)
    db.commit()


def list_jobs_dto(db: Session, limit: int = 15) -> dict[str, Any]:
    jobs = job_repo.list_recent(db, limit=limit)
    return {
        "history": [
            {
                "id": j.id,
                "query_prompt": j.query_prompt,
                "status": j.status,
                "progress_stage": j.progress_stage,
                "discovered_count": j.discovered_count,
                "viral_passed_count": j.viral_passed_count,
                "analyzed_count": j.analyzed_count,
                "error_message": j.error_message,
                "events": json.loads(j.events_log_json or "[]")[-6:],
                "created_at": j.created_at.isoformat() if j.created_at else None,
                "completed_at": j.completed_at.isoformat() if j.completed_at else None,
            }
            for j in jobs
        ]
    }


def get_job_dto(db: Session, job_id: str) -> Optional[dict[str, Any]]:
    j = job_repo.get_by_id(db, job_id)
    if not j:
        return None
    return {
        "id": j.id,
        "query_prompt": j.query_prompt,
        "status": j.status,
        "progress_stage": j.progress_stage,
        "discovered_count": j.discovered_count,
        "viral_passed_count": j.viral_passed_count,
        "analyzed_count": j.analyzed_count,
        "error_message": j.error_message,
        "synthesis_report_md": j.synthesis_report_md,
        "events": json.loads(j.events_log_json or "[]"),
        "created_at": j.created_at.isoformat() if j.created_at else None,
        "completed_at": j.completed_at.isoformat() if j.completed_at else None,
    }


def run_funnel_ingestion(
    db: Session,
    candidates: list[RawVideoCandidate],
    query_prompt: str = "manual_ingest",
    min_viral_tier: str = "B",
    download_media: bool = True,
    max_harvest: int = 10,
    existing_job: Optional[CollectionJob] = None,
) -> PipelineRunSummary:
    min_rank = TIER_RANK.get(min_viral_tier.upper(), 2)

    job = existing_job
    if not job:
        job = CollectionJob(
            query_prompt=query_prompt,
            status="running",
            progress_stage="viral_gate",
            discovered_count=len(candidates),
            events_log_json="[]",
        )
        job_repo.add(db, job)
        db.commit()
    else:
        job.status = "running"
        job.discovered_count = len(candidates)
        db.commit()

    _record_job_event(
        db,
        job,
        "stage",
        "viral_gate",
        f"候选元数据 {len(candidates)} 条，正在执行双轨爆款闸门打分...",
    )
    summary = PipelineRunSummary(job_id=job.id, discovered_count=len(candidates))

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
        video = _upsert_creator_and_video(db, cand, traffic_type, v_cat, sub_cat, v_score, job.id)
        assert video.id is not None

        _record_job_event(
            db,
            job,
            "item_progress",
            "deep_harvest",
            f"正在拉取入围爆款 [{v_score.viral_tier}级 · {v_score.viral_score:.1f}分] {video.title[:36]}...",
            extra={"video_id": video.id, "tier": v_score.viral_tier},
        )

        media_outcome = HarvestedMediaOutcome()
        if download_media:
            media_outcome = _harvest_video_media(db, video, cand)

        vlm_payload = try_call_external_vlm(
            video,
            media_outcome.contact_sheet_path,
            asr_result=media_outcome.asr_result,
            ocr_summary=media_outcome.ocr_summary,
        )
        if vlm_payload:
            if media_outcome.asr_result and not vlm_payload.transcript_full_text:
                vlm_payload.transcript_full_text = media_outcome.asr_result.full_text
                vlm_payload.speech_wpm_override = media_outcome.asr_result.speech_wpm
            if media_outcome.ocr_summary and not vlm_payload.ocr_highlights_text:
                vlm_payload.ocr_highlights_text = media_outcome.ocr_summary.highlights_text
            if media_outcome.qr_summary and not vlm_payload.extracted_qr_urls:
                vlm_payload.extracted_qr_urls = list(media_outcome.qr_summary.qr_urls)
            commit_analysis_to_db(db, video, vlm_payload, model_name=settings.vlm_model)
        else:
            baseline_payload = build_baseline_analysis_payload(
                video,
                asr_result=media_outcome.asr_result,
                qr_summary=media_outcome.qr_summary,
                ocr_summary=media_outcome.ocr_summary,
            )
            model_tag = (
                f"baseline+{media_outcome.asr_result.source}"
                if media_outcome.asr_result
                else "deterministic-baseline"
            )
            commit_analysis_to_db(db, video, baseline_payload, model_name=model_tag)

        auto_ground_video(db, video, cand, media_outcome=media_outcome)
        sync_video_fts(db, video.id)
        db.commit()

        summary.harvested_video_ids.append(video.id)
        _record_job_event(
            db,
            job,
            "item_completed",
            "deep_harvest",
            f"已完成入库与原图溯源: #{video.id} {video.title[:38]}",
            extra={"video_id": video.id, "tier": v_score.viral_tier},
        )

    audit_and_heal_database_assets(db, auto_fix=True)

    job.viral_passed_count = summary.viral_passed_count
    job.analyzed_count = len(summary.harvested_video_ids)
    job.status = "completed"
    job.completed_at = utc_now()
    db.commit()

    if summary.harvested_video_ids:
        synthesize_viral_insights(db, job_id=job.id, min_tier="C")

    _record_job_event(
        db,
        job,
        "job_completed",
        "completed",
        f"采集任务完成：发现 {summary.discovered_count} 条 → 入库爆款 {len(summary.harvested_video_ids)} 条",
        extra={"video_ids": summary.harvested_video_ids},
    )
    return summary


def execute_background_job_worker(job_id: str, mode: str, payload: dict[str, Any]) -> None:
    """Background worker operating inside its own standalone SQLAlchemy session scope."""
    with session_scope() as db:
        job = job_repo.get_by_id(db, job_id)
        if not job:
            return
        try:
            category = payload.get("category") or None
            landing_url = (payload.get("landing_url") or "").strip() or None

            if mode == "url":
                url = str(payload.get("video_url") or "").strip()
                _record_job_event(db, job, "stage", "discovery", f"正在解析单链元数据: {url[:60]}")
                cand: Optional[RawVideoCandidate] = None
                if "bilibili.com/video/BV" in url:
                    m = re.search(r"(BV[0-9A-Za-z]{10})", url)
                    if m:
                        conn = BilibiliPublicConnector()
                        with httpx.Client(
                            timeout=20.0,
                            follow_redirects=True,
                            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/"},
                        ) as client:
                            cand = conn._enrich_bvid_detail(client, m.group(1), {}, seed_category=category)
                else:
                    cand = YtDlpUniversalConnector().fetch_single_url(url, seed_category=category)

                if not cand:
                    job.status = "failed"
                    job.error_message = "无法从该 URL 提取视频元数据"
                    db.commit()
                    _record_job_event(db, job, "job_failed", "failed", job.error_message)
                    return

                if landing_url:
                    cand.landing_page_url = landing_url
                candidates = [cand]
                min_tier = "C"
                max_harvest = 1
            else:
                query = str(payload.get("query") or "").strip()
                src = str(payload.get("source") or "bilibili").lower()
                limit = int(payload.get("limit") or 6)
                max_harvest = int(payload.get("max_harvest") or 2)
                max_rounds = int(payload.get("max_rounds") or 2)
                min_tier = str(payload.get("min_tier") or "B").upper()

                _record_job_event(db, job, "stage", "discovery", f"正在执行多轮候选发现 ({src}: {query})...")
                diag: Optional[str] = None

                def _discover_fn(q_term: str) -> list[RawVideoCandidate]:
                    nonlocal diag
                    if src == "bilibili":
                        return BilibiliPublicConnector().discover(q_term, limit=limit, seed_category=category)
                    if src in ("douyin", "xiaohongshu", "xhs", "tiktok"):
                        plat = "xiaohongshu" if src == "xhs" else src
                        c_soc = OpenCLISocialConnector(platform=plat)
                        res_c = c_soc.discover(q_term, limit=limit, seed_category=category)
                        diag = c_soc.last_diagnostic
                        return res_c
                    if src in ("meta_ads", "meta_ad_library", "fb_ads"):
                        c_meta = MetaAdLibraryConnector()
                        res_c = c_meta.discover(q_term, limit=limit, seed_category=category)
                        diag = c_meta.last_diagnostic
                        return res_c
                    if src in ("tiktok_ads", "tiktok_top_ads"):
                        c_tt = TikTokTopAdsConnector()
                        res_c = c_tt.discover(q_term, limit=limit, seed_category=category)
                        diag = c_tt.last_diagnostic
                        return res_c
                    return YtDlpUniversalConnector().discover(
                        q_term, limit=limit, seed_category=category, search_engine="ytsearch"
                    )

                hunt_res = discover_with_adaptive_replenish(
                    seed_query=query,
                    discover_fn=_discover_fn,
                    category=category,
                    min_tier=min_tier,
                    max_harvest=max_harvest,
                    max_rounds=max(1, min(3, max_rounds)),
                )
                candidates = hunt_res.candidates
                if not candidates:
                    job.status = "failed"
                    job.error_message = f"未检索到候选样本 ({diag or '0 条结果'})"
                    db.commit()
                    _record_job_event(db, job, "job_failed", "failed", job.error_message)
                    return

            summary = run_funnel_ingestion(
                db,
                candidates,
                query_prompt=job.query_prompt,
                min_viral_tier=min_tier,
                download_media=True,
                max_harvest=max_harvest,
                existing_job=job,
            )
            if landing_url and summary.harvested_video_ids:
                for vid_id in summary.harvested_video_ids:
                    v_obj = video_repo.get_by_id(db, vid_id)
                    if v_obj:
                        ground_physical_product_from_url(
                            db, v_obj, landing_url, evidence_note="手动指定官网/落地页穿透母版原图"
                        )
        except Exception as exc:
            job.status = "failed"
            job.error_message = str(exc)
            db.commit()
            _record_job_event(db, job, "job_failed", "failed", f"任务执行异常: {exc}")


def _upsert_creator_and_video(
    db: Session,
    cand: RawVideoCandidate,
    traffic_type: str,
    v_cat: str,
    sub_cat: Optional[str],
    v_score,
    job_id: str,
) -> Video:
    creator = creator_repo.get_by_platform_id(db, cand.platform, cand.creator_id)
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
        creator_repo.add(db, creator)
        db.flush()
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

    video = video_repo.get_by_dedup_key(db, cand.dedup_key)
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
        video_repo.add(db, video)
        db.flush()
    else:
        video.last_job_id = job_id
        video.latest_views = cand.views if cand.views is not None else video.latest_views
        video.latest_likes = cand.likes if cand.likes is not None else video.latest_likes
        video.latest_favorites = cand.favorites if cand.favorites is not None else video.latest_favorites
        video.latest_comments = cand.comments if cand.comments is not None else video.latest_comments
        video.latest_shares = cand.shares if cand.shares is not None else video.latest_shares
        video.active_ad_days = cand.active_ad_days if cand.active_ad_days is not None else video.active_ad_days

    assert video.id is not None
    video_snapshot_repo.add(
        db,
        VideoMetricSnapshot(
            video_id=video.id,
            views=cand.views,
            likes=cand.likes,
            favorites=cand.favorites,
            comments=cand.comments,
            shares=cand.shares,
            active_ad_days=cand.active_ad_days,
            ad_variant_count=cand.ad_variant_count,
        ),
    )

    eval_row = viral_eval_repo.get_by_video_id(db, video.id)
    if not eval_row:
        eval_row = ViralEvaluation(video_id=video.id)
        viral_eval_repo.add(db, eval_row)
    eval_row.scoring_track = v_score.scoring_track
    eval_row.viral_tier = v_score.viral_tier
    eval_row.viral_score = v_score.viral_score
    eval_row.breakout_ratio = v_score.breakout_ratio
    eval_row.weighted_engagement_rate = v_score.weighted_engagement_rate
    eval_row.daily_velocity_score = v_score.daily_velocity_score
    eval_row.ad_longevity_score = v_score.ad_longevity_score
    eval_row.matched_reasons_json = json.dumps(v_score.reasons, ensure_ascii=False)
    eval_row.evaluated_at = utc_now()
    db.commit()
    return video


def _harvest_video_media(db: Session, video: Video, cand: RawVideoCandidate) -> HarvestedMediaOutcome:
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
        dl.local_path, video.dedup_key, duration_sec=video.duration_sec or 15.0
    )
    video.cuts_first_3s = bundle.cuts_first_3s
    video.avg_shot_len_sec = bundle.avg_shot_len_sec

    assert video.id is not None
    old_frames = video_asset_repo.list_by_video_id(
        db, video.id, asset_types=["video_keyframe", "contact_sheet"]
    )
    for ofr in old_frames:
        video_asset_repo.delete(db, ofr)

    if bundle.contact_sheet_rel_path and bundle.contact_sheet_path:
        video_asset_repo.add(
            db,
            VideoAsset(
                video_id=video.id,
                asset_type="contact_sheet",
                asset_slot="contact_sheet",
                provenance="video_lossless_frame",
                timestamp_sec=0.0,
                angle_or_ui_note="带秒数编号全片关键帧拼图",
                local_rel_path=bundle.contact_sheet_rel_path,
            ),
        )

    frame_paths: list[Path] = []
    for fr in bundle.frames:
        frame_paths.append(fr.local_path)
        video_asset_repo.add(
            db,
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
            ),
        )

    qr_summary = scan_frames_for_qr_and_sun_codes(frame_paths)
    ocr_summary = run_ocr_on_keyframes(frame_paths)
    asr_result = transcribe_video_best_effort(
        dl.local_path, source_url=video.source_url, platform=video.platform, enable_offline_asr=True
    )

    db.commit()
    return HarvestedMediaOutcome(
        contact_sheet_path=bundle.contact_sheet_path,
        local_video_path=dl.local_path,
        asr_result=asr_result,
        qr_summary=qr_summary,
        ocr_summary=ocr_summary,
    )


def auto_ground_video(
    db: Session,
    video: Video,
    cand: RawVideoCandidate,
    media_outcome: Optional[HarvestedMediaOutcome] = None,
) -> None:
    if video.promoted_entity_id:
        return

    qr_url = (
        media_outcome.qr_summary.qr_urls[0]
        if (media_outcome and media_outcome.qr_summary and media_outcome.qr_summary.qr_urls)
        else None
    )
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
            db, video, target_web_url, evidence_note=f"{note_src}: {target_web_url}"
        )
        if ent:
            return

    asr_blob = (media_outcome.asr_result.full_text if (media_outcome and media_outcome.asr_result) else "") or ""
    ocr_blob = (media_outcome.ocr_summary.highlights_text if (media_outcome and media_outcome.ocr_summary) else "") or ""
    full_text = f"{video.title} {video.description or ''} {cand.creator_name} {asr_blob} {ocr_blob}"
    blob = full_text.lower()

    if video.vertical_category == "finance_microloan":
        for kw, app_term, country in KNOWN_FINANCE_APPS:
            if kw in blob:
                ground_app_entity(
                    db,
                    video,
                    app_term,
                    country=country,
                    evidence_note=f"标题/口播/OCR命中持牌信贷产品词『{kw}』",
                )
                return

    if video.vertical_category == "short_drama":
        drama_title_match = re.search(r"《([^》]{2,36})》", full_text)
        extracted_drama_name = drama_title_match.group(1) if drama_title_match else None
        for kw, app_term, country in KNOWN_DRAMA_PLATFORMS:
            if kw in blob:
                ground_app_entity(
                    db,
                    video,
                    app_term,
                    country=country,
                    evidence_note=f"命中短剧承载剧场/平台『{app_term}』",
                    is_short_drama_carrier=True,
                    drama_title_override=extracted_drama_name or f"{app_term} 热投剧集: {video.title[:28]}",
                )
                return
        if extracted_drama_name:
            ground_app_entity(
                db,
                video,
                "红果免费短剧",
                country="cn",
                evidence_note=f"提取原剧名《{extracted_drama_name}》并关联主流免费短剧播放端",
                is_short_drama_carrier=True,
                drama_title_override=f"《{extracted_drama_name}》",
            )
