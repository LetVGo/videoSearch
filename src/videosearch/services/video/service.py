from __future__ import annotations

import json
from typing import Any, Optional

from sqlalchemy.orm import Session

from videosearch.entities.video import VideoAsset
from videosearch.media.asr import align_asr_to_segment_window, transcribe_video_best_effort
from videosearch.media.ocr_scanner import run_ocr_on_keyframes
from videosearch.media.qr_scanner import scan_frames_for_qr_and_sun_codes
from videosearch.media.validator import normalize_data_rel_path, validate_image_asset_file
from videosearch.repositories.entity_repo import creator_repo, promoted_entity_repo, video_asset_repo
from videosearch.repositories.fts_repo import query_fts_video_ids
from videosearch.repositories.video_repo import (
    video_analysis_repo,
    video_repo,
    video_segment_repo,
    viral_eval_repo,
)
from videosearch.scoring.classifier import extract_search_passcodes
from videosearch.services.analysis.service import sync_video_fts


def media_url_with_mtime(rel_path: Optional[str]) -> Optional[str]:
    if not rel_path:
        return None
    norm, target, _ = normalize_data_rel_path(rel_path)
    clean_rel = norm or rel_path
    if target and target.is_file():
        return f"/media/{clean_rel}?v={int(target.stat().st_mtime)}"
    return f"/media/{clean_rel}"


def get_library_stats(db: Session) -> dict[str, Any]:
    videos = video_repo.list_all(db)
    evals = viral_eval_repo.map_by_video_id(db)
    entities = promoted_entity_repo.list_all(db)

    by_cat: dict[str, int] = {}
    by_tier: dict[str, int] = {"S": 0, "A": 0, "B": 0, "C": 0}
    for v in videos:
        by_cat[v.vertical_category] = by_cat.get(v.vertical_category, 0) + 1
        ev = evals.get(v.id) if v.id is not None else None
        if ev and ev.viral_tier in by_tier:
            by_tier[ev.viral_tier] += 1

    return {
        "total_videos": len(videos),
        "total_entities": len(entities),
        "by_category": by_cat,
        "by_tier": by_tier,
    }


def list_videos_summary(
    db: Session,
    category: Optional[str] = None,
    tier: Optional[str] = None,
    traffic_type: Optional[str] = None,
    q: Optional[str] = None,
) -> list[dict[str, Any]]:
    matched_ids: Optional[list[int]] = None
    if q and q.strip():
        matched_ids = query_fts_video_ids(db, q.strip())
        if not matched_ids:
            return []

    videos = video_repo.list_filtered(
        db, category=category, traffic_type=traffic_type, video_ids=matched_ids
    )
    eval_map = viral_eval_repo.map_by_video_id(db)
    entity_map = promoted_entity_repo.map_by_id(db)
    analysis_map = video_analysis_repo.map_by_video_id(db)
    allowed_tiers = {t.strip().upper() for t in tier.split(",")} if tier else None

    items: list[dict[str, Any]] = []
    for v in videos:
        if v.id is None:
            continue
        ev = eval_map.get(v.id)
        v_tier = ev.viral_tier if ev else "C"
        if allowed_tiers and v_tier not in allowed_tiers:
            continue
        ent = entity_map.get(v.promoted_entity_id) if v.promoted_entity_id else None
        ana = analysis_map.get(v.id)

        kfs = video_asset_repo.list_by_video_id(db, v.id, asset_types=["video_keyframe"])
        thumb_url = media_url_with_mtime(kfs[0].local_rel_path) if kfs else None

        items.append(
            {
                "id": v.id,
                "platform": v.platform,
                "title": v.title,
                "source_url": v.source_url,
                "traffic_type": v.traffic_type,
                "vertical_category": v.vertical_category,
                "sub_category": v.sub_category,
                "duration_sec": v.duration_sec,
                "ai_disclosure": v.ai_disclosure,
                "cuts_first_3s": v.cuts_first_3s,
                "avg_shot_len_sec": v.avg_shot_len_sec,
                "views": v.latest_views,
                "likes": v.latest_likes,
                "favorites": v.latest_favorites,
                "active_ad_days": v.active_ad_days,
                "has_local_video": bool(v.local_video_rel_path),
                "viral_tier": v_tier,
                "viral_score": ev.viral_score if ev else 0.0,
                "viral_formula": ana.viral_formula if ana else None,
                "hook_type": ana.hook_type if ana else None,
                "thumb_media_url": thumb_url,
                "entity": (
                    {
                        "id": ent.id,
                        "kind": ent.entity_kind,
                        "name": ent.canonical_name,
                        "brand": ent.brand_or_developer,
                        "pack_mode": ent.asset_pack_mode,
                    }
                    if ent
                    else None
                ),
            }
        )

    items.sort(key=lambda x: x["viral_score"], reverse=True)
    return items


def serialize_original_asset(a: VideoAsset) -> dict[str, Any]:
    """Serialize authentic unmodified original master asset (100% original image, no cutout)."""
    vres = validate_image_asset_file(a.local_rel_path)
    rel_out = vres.normalized_rel_path or a.local_rel_path
    return {
        "id": a.id,
        "asset_type": a.asset_type,
        "asset_slot": a.asset_slot,
        "provenance": a.provenance,
        "width_px": vres.width or a.width_px,
        "height_px": vres.height or a.height_px,
        "byte_size": vres.byte_size,
        "verified": vres.ok,
        "verify_error": vres.error,
        "audit_status": a.audit_status or "approved",
        "audit_reason": a.audit_reason,
        "detected_angle": a.detected_angle,
        "timestamp_sec": a.timestamp_sec,
        "note": a.angle_or_ui_note,
        "media_url": media_url_with_mtime(rel_out),
        "original_source_url": a.original_source_url,
    }


def get_video_detail_dto(db: Session, video_id: int) -> Optional[dict[str, Any]]:
    v = video_repo.get_by_id(db, video_id)
    if not v or v.id is None:
        return None

    creator = creator_repo.get_by_id(db, v.creator_id) if v.creator_id else None
    ev = viral_eval_repo.get_by_video_id(db, v.id)
    ana = video_analysis_repo.get_by_video_id(db, v.id)
    segments = video_segment_repo.list_by_video_id(db, v.id)
    ent = promoted_entity_repo.get_by_id(db, v.promoted_entity_id) if v.promoted_entity_id else None

    video_assets = video_asset_repo.list_by_video_id(db, v.id)
    entity_assets: list[VideoAsset] = []
    sibling_hooks: list[dict[str, Any]] = []

    if ent and ent.id:
        entity_assets = video_asset_repo.list_by_entity_id(db, ent.id)
        siblings = video_repo.list_siblings_by_entity(db, ent.id, exclude_video_id=v.id)
        for sb in siblings:
            if sb.id is None:
                continue
            sb_ev = viral_eval_repo.get_by_video_id(db, sb.id)
            sb_ana = video_analysis_repo.get_by_video_id(db, sb.id)
            sibling_hooks.append(
                {
                    "id": sb.id,
                    "platform": sb.platform,
                    "title": sb.title,
                    "viral_tier": sb_ev.viral_tier if sb_ev else "C",
                    "viral_score": sb_ev.viral_score if sb_ev else 0.0,
                    "hook_type": sb_ana.hook_type if sb_ana else None,
                    "hook_first_3s_desc": sb_ana.hook_first_3s_desc if sb_ana else None,
                }
            )

    return {
        "id": v.id,
        "dedup_key": v.dedup_key,
        "platform": v.platform,
        "title": v.title,
        "description": v.description,
        "source_url": v.source_url,
        "video_stream_url": media_url_with_mtime(v.local_video_rel_path) if v.local_video_rel_path else None,
        "traffic_type": v.traffic_type,
        "vertical_category": v.vertical_category,
        "sub_category": v.sub_category,
        "duration_sec": v.duration_sec,
        "resolution": v.resolution,
        "ai_disclosure": v.ai_disclosure,
        "pacing": {
            "cuts_first_3s": v.cuts_first_3s,
            "avg_shot_len_sec": v.avg_shot_len_sec,
            "opening_audio_peak_db": v.opening_audio_peak_db,
            "bgm_title": v.bgm_title,
            "speech_wpm": ana.speech_wpm if ana else None,
        },
        "metrics": {
            "views": v.latest_views,
            "likes": v.latest_likes,
            "favorites": v.latest_favorites,
            "comments": v.latest_comments,
            "shares": v.latest_shares,
            "impressions_range": v.impressions_range,
            "active_ad_days": v.active_ad_days,
            "disclosed_cvr": v.disclosed_cvr,
            "platform_cvr_tier": v.platform_cvr_tier,
        },
        "creator": (
            {
                "name": creator.handle_or_name,
                "profile_url": creator.profile_url,
                "bio_official_site_url": creator.bio_official_site_url,
                "follower_count": creator.follower_count,
            }
            if creator
            else None
        ),
        "viral": (
            {
                "track": ev.scoring_track,
                "tier": ev.viral_tier,
                "score": ev.viral_score,
                "breakout_ratio": ev.breakout_ratio,
                "reasons": json.loads(ev.matched_reasons_json or "[]"),
            }
            if ev
            else None
        ),
        "analysis": (
            {
                "summary_overview": ana.summary_overview,
                "hook_type": ana.hook_type,
                "hook_first_3s_desc": ana.hook_first_3s_desc,
                "creative_format": ana.creative_format,
                "value_proposition": ana.value_proposition,
                "proof_mechanism": ana.proof_mechanism,
                "audience_motivation": ana.audience_motivation,
                "viral_formula": ana.viral_formula,
                "compliance_flags": json.loads(ana.compliance_flags_json or "[]"),
                "extracted_qr_urls": json.loads(ana.extracted_qr_urls_json or "[]"),
                "extracted_search_passcodes": json.loads(ana.extracted_search_passcodes_json or "[]"),
                "transcript_full_text": ana.transcript_full_text,
                "ocr_highlights_text": ana.ocr_highlights_text,
                "model_name": ana.model_name,
            }
            if ana
            else None
        ),
        "segments": [
            {
                "seq": s.seq_order,
                "start_sec": s.start_sec,
                "end_sec": s.end_sec,
                "role": s.segment_role,
                "visual_description": s.visual_description,
                "dialogue_or_caption": s.dialogue_or_caption,
            }
            for s in segments
        ],
        "entity": (
            {
                "id": ent.id,
                "entity_key": ent.entity_key,
                "entity_kind": ent.entity_kind,
                "canonical_name": ent.canonical_name,
                "brand_or_developer": ent.brand_or_developer,
                "model_or_bundle_id": ent.model_or_bundle_id,
                "seller_price_display": ent.seller_price_display,
                "official_site_url": ent.official_site_url,
                "primary_store_url": ent.primary_store_url,
                "asset_pack_mode": ent.asset_pack_mode,
                "match_level": ent.match_level,
                "grounding_confidence": ent.grounding_confidence,
                "evidence_chain": json.loads(ent.evidence_chain_json or "[]"),
                "assets": [serialize_original_asset(a) for a in entity_assets],
                "sibling_viral_hooks": sibling_hooks,
            }
            if ent
            else None
        ),
        "video_assets": [serialize_original_asset(a) for a in video_assets],
    }


def list_multi_sheet_table_dto(db: Session) -> list[dict[str, Any]]:
    videos = video_repo.list_all(db)
    eval_map = viral_eval_repo.map_by_video_id(db)
    ana_map = video_analysis_repo.map_by_video_id(db)
    ent_map = promoted_entity_repo.map_by_id(db)

    out: list[dict[str, Any]] = []
    for v in videos:
        if v.id is None:
            continue
        ev = eval_map.get(v.id)
        ana = ana_map.get(v.id)
        ent = ent_map.get(v.promoted_entity_id) if v.promoted_entity_id else None
        segs = video_segment_repo.list_by_video_id(db, v.id)

        assets: list[VideoAsset] = []
        if ent and ent.id:
            assets = [
                a
                for a in video_asset_repo.list_by_entity_id(db, ent.id)
                if (a.audit_status or "approved") == "approved"
            ]
        if not assets:
            assets = video_asset_repo.list_by_video_id(db, v.id, asset_types=["video_keyframe"])

        thumbs = []
        for a in assets[:4]:
            url = media_url_with_mtime(a.local_rel_path)
            if url:
                thumbs.append(
                    {
                        "slot": a.asset_slot,
                        "res": f"{a.width_px or ''}×{a.height_px or ''}".strip("×") or "原图",
                        "url": url,
                        "raw_url": url,
                        "note": a.audit_reason or a.angle_or_ui_note or a.asset_slot,
                    }
                )

        kfs = video_asset_repo.list_by_video_id(db, v.id, asset_types=["video_keyframe"])
        poster_url = media_url_with_mtime(kfs[0].local_rel_path) if kfs else (thumbs[0]["url"] if thumbs else None)

        out.append(
            {
                "id": v.id,
                "platform": v.platform,
                "category": v.vertical_category,
                "traffic_type": v.traffic_type,
                "tier": ev.viral_tier if ev else "C",
                "score": ev.viral_score if ev else 0.0,
                "title": v.title,
                "source_url": v.source_url,
                "video_stream_url": media_url_with_mtime(v.local_video_rel_path) if v.local_video_rel_path else None,
                "poster_url": poster_url,
                "duration_sec": v.duration_sec,
                "avg_shot_len_sec": v.avg_shot_len_sec,
                "ai_disclosure": v.ai_disclosure,
                "views": v.latest_views,
                "likes": v.latest_likes,
                "favorites": v.latest_favorites,
                "active_ad_days": v.active_ad_days,
                "impressions_range": v.impressions_range,
                "viral_formula": ana.viral_formula if ana else None,
                "segment_items": [
                    {
                        "start_sec": s.start_sec,
                        "end_sec": s.end_sec,
                        "role": s.segment_role,
                        "text": f"{s.start_sec:.1f}-{s.end_sec:.1f}s [{s.segment_role}] {s.visual_description}",
                    }
                    for s in segs
                ],
                "entity_name": ent.canonical_name if ent else None,
                "entity_kind": ent.entity_kind if ent else None,
                "entity_brand": ent.brand_or_developer if ent else None,
                "entity_url": (ent.official_site_url or ent.primary_store_url) if ent else None,
                "thumbs": thumbs,
            }
        )
    out.sort(key=lambda x: x["score"], reverse=True)
    return out


def enrich_video_asr_ocr_qr(db: Session, video_id: int) -> Optional[dict[str, Any]]:
    v = video_repo.get_by_id(db, video_id)
    if not v or v.id is None:
        return None
    v_abs = None
    if v.local_video_rel_path:
        _, p_abs, _ = normalize_data_rel_path(v.local_video_rel_path)
        if p_abs and p_abs.is_file():
            v_abs = p_abs

    asr_res = transcribe_video_best_effort(v_abs, source_url=v.source_url, platform=v.platform)
    kf_assets = video_asset_repo.list_by_video_id(db, v.id, asset_types=["video_keyframe"])
    kf_paths = []
    for ka in kf_assets:
        _, kp, _ = normalize_data_rel_path(ka.local_rel_path)
        if kp and kp.is_file():
            kf_paths.append(kp)

    qr_res = scan_frames_for_qr_and_sun_codes(kf_paths) if kf_paths else None
    ocr_res = run_ocr_on_keyframes(kf_paths) if kf_paths else None

    ana = video_analysis_repo.get_by_video_id(db, v.id)
    if ana:
        if asr_res and asr_res.full_text:
            ana.transcript_full_text = asr_res.full_text
            if asr_res.speech_wpm:
                ana.speech_wpm = asr_res.speech_wpm
            if asr_res.hook_first_3s_text:
                ana.hook_first_3s_desc = f"前3秒实测口播：「{asr_res.hook_first_3s_text[:64]}」"
            if asr_res.source not in (ana.model_name or ""):
                ana.model_name = f"{ana.model_name}+{asr_res.source}"
        if ocr_res and ocr_res.highlights_text:
            ana.ocr_highlights_text = ocr_res.highlights_text

        codes = json.loads(ana.extracted_search_passcodes_json or "[]")
        blob = f"{asr_res.full_text if asr_res else ''} {ocr_res.highlights_text if ocr_res else ''}"
        for c in extract_search_passcodes(blob):
            if c not in codes:
                codes.append(c)
        if qr_res:
            for n in [*qr_res.qr_raw_texts, *qr_res.sun_code_notes]:
                if n not in codes:
                    codes.append(n)
            ana.extracted_qr_urls_json = json.dumps(qr_res.qr_urls, ensure_ascii=False)
        ana.extracted_search_passcodes_json = json.dumps(codes, ensure_ascii=False)

        if asr_res:
            segs = video_segment_repo.list_by_video_id(db, v.id)
            for seg in segs:
                aligned = align_asr_to_segment_window(asr_res, seg.start_sec, seg.end_sec)
                if aligned:
                    seg.dialogue_or_caption = aligned

        db.commit()
        sync_video_fts(db, v.id)
        db.commit()

    return {
        "status": "ok" if ((asr_res and asr_res.full_text) or (ocr_res and ocr_res.highlights_text)) else "empty",
        "asr_source": asr_res.source if asr_res else None,
        "speech_wpm": asr_res.speech_wpm if asr_res else None,
        "hook_first_3s_text": asr_res.hook_first_3s_text if asr_res else None,
        "transcript_full_text": asr_res.full_text if asr_res else None,
        "ocr_highlights_text": ocr_res.highlights_text if ocr_res else None,
        "qr_urls": qr_res.qr_urls if qr_res else [],
    }
