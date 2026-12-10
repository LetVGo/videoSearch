from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import BackgroundTasks, Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from sqlmodel import select

from videosearch.config import settings
from videosearch.db.models import (
    CollectionJob,
    Creator,
    PromotedEntity,
    Video,
    VideoAnalysis,
    VideoAsset,
    VideoSegment,
    ViralEvaluation,
    utc_now,
)
from videosearch.db.session import get_session, init_db, search_video_ids_fts
from videosearch.exporters.excel_exporter import export_videos_to_excel
from videosearch.exporters.remake_kit_exporter import export_remake_kit
from videosearch.media.validator import (
    audit_and_heal_database_assets,
    normalize_data_rel_path,
    validate_image_asset_file,
)

app = FastAPI(
    title="VideoSearch Workbench API",
    version="0.2.0",
    description="Local-first viral short-video breakdown, SenseVoice ASR, Insights Synthesizer & master asset pack server.",
)


@app.on_event("startup")
def _on_startup() -> None:
    init_db()
    with get_session() as session:
        audit_and_heal_database_assets(session, auto_fix=True)


@app.get("/", response_class=HTMLResponse)
def serve_workbench() -> HTMLResponse:
    html_file = Path(__file__).with_name("workbench.html")
    return HTMLResponse(
        html_file.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


def _media_url_with_mtime(rel_path: Optional[str]) -> Optional[str]:
    if not rel_path:
        return None
    norm, target, _ = normalize_data_rel_path(rel_path)
    clean_rel = norm or rel_path
    if target and target.is_file():
        return f"/media/{clean_rel}?v={int(target.stat().st_mtime)}"
    return f"/media/{clean_rel}"


@app.get("/api/v1/stats")
def get_stats() -> dict[str, Any]:
    with get_session() as session:
        videos = list(session.exec(select(Video)).all())
        evals = {e.video_id: e for e in session.exec(select(ViralEvaluation)).all()}
        entities = list(session.exec(select(PromotedEntity)).all())

        by_cat: dict[str, int] = {}
        by_tier: dict[str, int] = {"S": 0, "A": 0, "B": 0, "C": 0}
        for v in videos:
            by_cat[v.vertical_category] = by_cat.get(v.vertical_category, 0) + 1
            ev = evals.get(v.id)
            if ev and ev.viral_tier in by_tier:
                by_tier[ev.viral_tier] += 1

        return {
            "total_videos": len(videos),
            "total_entities": len(entities),
            "by_category": by_cat,
            "by_tier": by_tier,
        }


@app.get("/api/v1/videos")
def list_videos(
    category: Optional[str] = Query(default=None),
    tier: Optional[str] = Query(default=None),
    traffic_type: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
) -> list[dict[str, Any]]:
    with get_session() as session:
        stmt = select(Video)
        if category:
            stmt = stmt.where(Video.vertical_category == category)
        if traffic_type:
            stmt = stmt.where(Video.traffic_type == traffic_type)
        if q and q.strip():
            matched_ids = search_video_ids_fts(session, q.strip())
            if not matched_ids:
                return []
            stmt = stmt.where(Video.id.in_(matched_ids))

        videos = list(session.exec(stmt).all())
        eval_map = {e.video_id: e for e in session.exec(select(ViralEvaluation)).all()}
        entity_map = {e.id: e for e in session.exec(select(PromotedEntity)).all()}
        analysis_map = {a.video_id: a for a in session.exec(select(VideoAnalysis)).all()}

        allowed_tiers = {t.strip().upper() for t in tier.split(",")} if tier else None

        items: list[dict[str, Any]] = []
        for v in videos:
            ev = eval_map.get(v.id)
            v_tier = ev.viral_tier if ev else "C"
            if allowed_tiers and v_tier not in allowed_tiers:
                continue
            ent = entity_map.get(v.promoted_entity_id) if v.promoted_entity_id else None
            ana = analysis_map.get(v.id)

            # Pick verified cover preview image
            thumb_asset = session.exec(
                select(VideoAsset).where(
                    VideoAsset.video_id == v.id,
                    VideoAsset.asset_type == "video_keyframe",
                )
            ).first()
            thumb_rel = None
            if thumb_asset:
                t_norm, _, _ = normalize_data_rel_path(thumb_asset.local_rel_path)
                thumb_rel = t_norm or thumb_asset.local_rel_path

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
                    "viral_tier": v_tier,
                    "viral_score": ev.viral_score if ev else 0.0,
                    "viral_formula": ana.viral_formula if ana else None,
                    "hook_type": ana.hook_type if ana else None,
                    "thumb_media_url": f"/media/{thumb_rel}" if thumb_rel else None,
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


@app.get("/api/v1/videos/{video_id}")
def get_video_detail(video_id: int) -> dict[str, Any]:
    with get_session() as session:
        v = session.get(Video, video_id)
        if not v:
            raise HTTPException(status_code=404, detail="Video not found")

        creator = session.get(Creator, v.creator_id) if v.creator_id else None
        ev = session.exec(select(ViralEvaluation).where(ViralEvaluation.video_id == v.id)).first()
        ana = session.exec(select(VideoAnalysis).where(VideoAnalysis.video_id == v.id)).first()
        segments = list(
            session.exec(
                select(VideoSegment).where(VideoSegment.video_id == v.id).order_by(VideoSegment.seq_order)
            ).all()
        )
        ent = session.get(PromotedEntity, v.promoted_entity_id) if v.promoted_entity_id else None

        video_assets = list(session.exec(select(VideoAsset).where(VideoAsset.video_id == v.id)).all())
        entity_assets: list[VideoAsset] = []
        sibling_hooks: list[dict[str, Any]] = []

        if ent and ent.id:
            entity_assets = list(
                session.exec(select(VideoAsset).where(VideoAsset.entity_id == ent.id)).all()
            )
            siblings = list(
                session.exec(
                    select(Video).where(Video.promoted_entity_id == ent.id, Video.id != v.id)
                ).all()
            )
            for sb in siblings:
                sb_ev = session.exec(select(ViralEvaluation).where(ViralEvaluation.video_id == sb.id)).first()
                sb_ana = session.exec(select(VideoAnalysis).where(VideoAnalysis.video_id == sb.id)).first()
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

        def _serialize_asset(a: VideoAsset) -> dict[str, Any]:
            vres = validate_image_asset_file(a.local_rel_path)
            rel_out = vres.normalized_rel_path or a.local_rel_path
            clean_url: Optional[str] = None
            if a.clean_cutout_rel_path:
                cres = validate_image_asset_file(a.clean_cutout_rel_path)
                if cres.ok and cres.normalized_rel_path:
                    clean_url = _media_url_with_mtime(cres.normalized_rel_path)
            rgba_url: Optional[str] = None
            if a.transparent_png_rel_path:
                rres = validate_image_asset_file(a.transparent_png_rel_path)
                if rres.ok and rres.normalized_rel_path:
                    rgba_url = _media_url_with_mtime(rres.normalized_rel_path)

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
                "audit_status": getattr(a, "audit_status", "approved") or "approved",
                "audit_reason": getattr(a, "audit_reason", None),
                "detected_angle": getattr(a, "detected_angle", None),
                "clean_cutout_url": clean_url,
                "transparent_png_url": rgba_url,
                "timestamp_sec": a.timestamp_sec,
                "note": a.angle_or_ui_note,
                "media_url": _media_url_with_mtime(rel_out),
                "original_source_url": a.original_source_url,
            }

        return {
            "id": v.id,
            "dedup_key": v.dedup_key,
            "platform": v.platform,
            "title": v.title,
            "description": v.description,
            "source_url": v.source_url,
            "video_stream_url": f"/media/{v.local_video_rel_path}" if v.local_video_rel_path else None,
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
                    "assets": [_serialize_asset(a) for a in entity_assets],
                    "sibling_viral_hooks": sibling_hooks,
                }
                if ent
                else None
            ),
            "video_assets": [_serialize_asset(a) for a in video_assets],
        }


_LIVE_JOB_NOTES: dict[str, str] = {}


def _execute_background_hunt(
    ui_task_id: str,
    mode: str,
    payload: dict[str, Any],
) -> None:
    from videosearch.connectors.opencli_and_ads import (
        MetaAdLibraryConnector,
        OpenCLISocialConnector,
        TikTokTopAdsConnector,
    )
    from videosearch.connectors.sources import BilibiliPublicConnector, YtDlpUniversalConnector
    from videosearch.grounding.entity_resolver import ground_physical_product_from_url
    from videosearch.grounding.product_auditor import (
        apply_entity_audit_and_cutout,
        try_audit_entity_via_external_vlm,
    )
    from videosearch.pipeline import run_funnel_ingestion

    try:
        category = payload.get("category") or None
        landing_url = (payload.get("landing_url") or "").strip() or None

        if mode == "url":
            url = str(payload.get("video_url") or "").strip()
            _LIVE_JOB_NOTES[ui_task_id] = f"running: 正在解析单链元数据 ({url[:48]}...)"
            if "bilibili.com/video/BV" in url:
                import re
                import httpx

                m = re.search(r"(BV[0-9A-Za-z]{10})", url)
                cand = None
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
                _LIVE_JOB_NOTES[ui_task_id] = "failed: 无法从该 URL 提取视频元数据"
                return
            if landing_url:
                cand.landing_page_url = landing_url
            candidates = [cand]
            q_prompt = f"web_url:{url}"
            min_tier = "C"
            max_harvest = 1
        else:
            query = str(payload.get("query") or "").strip()
            src = str(payload.get("source") or "bilibili").lower()
            limit = int(payload.get("limit") or 6)
            max_harvest = int(payload.get("max_harvest") or 2)
            min_tier = str(payload.get("min_tier") or "B").upper()
            _LIVE_JOB_NOTES[ui_task_id] = f"running: Stage 1 检索候选 ({src}: {query})"

            from videosearch.agents.hunter import discover_with_adaptive_replenish

            diag = None

            def _discover_fn(q_term: str):
                nonlocal diag
                if src == "bilibili":
                    return BilibiliPublicConnector().discover(q_term, limit=limit, seed_category=category)
                if src in ("douyin", "xiaohongshu", "tiktok"):
                    c_soc = OpenCLISocialConnector(platform=src)
                    res_c = c_soc.discover(q_term, limit=limit, seed_category=category)
                    diag = c_soc.last_diagnostic
                    return res_c
                if src == "meta_ads":
                    c_meta = MetaAdLibraryConnector()
                    res_c = c_meta.discover(q_term, limit=limit, seed_category=category)
                    diag = c_meta.last_diagnostic
                    return res_c
                if src == "tiktok_ads":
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
                max_rounds=2,
            )
            candidates = hunt_res.candidates

            if not candidates:
                _LIVE_JOB_NOTES[ui_task_id] = f"failed: 未检索到候选 ({diag or '0 条结果'})"
                return
            q_prompt = f"{src}:{query}"

        _LIVE_JOB_NOTES[ui_task_id] = f"running: Stage 2/3 爆款打分、下载抽帧与官网穿透 ({len(candidates)} 条候选)..."
        with get_session() as session:
            summary = run_funnel_ingestion(
                session,
                candidates,
                query_prompt=q_prompt,
                min_viral_tier=min_tier,
                download_media=True,
                max_harvest=max_harvest,
            )
            if landing_url and summary.harvested_video_ids:
                for vid_id in summary.harvested_video_ids:
                    v_obj = session.get(Video, vid_id)
                    if v_obj:
                        ent = ground_physical_product_from_url(
                            session, v_obj, landing_url, evidence_note="工作台手动指定官网/落地页穿透"
                        )
                        if ent and ent.id and settings.vlm_api_key:
                            vlm_pl = try_audit_entity_via_external_vlm(session, ent.id)
                            if vlm_pl:
                                apply_entity_audit_and_cutout(session, vlm_pl)

            _LIVE_JOB_NOTES[ui_task_id] = (
                f"completed: 完成！候选 {summary.discovered_count} 条 -> 入库爆款 {len(summary.harvested_video_ids)} 条 "
                f"(IDs: {summary.harvested_video_ids})"
            )
    except Exception as exc:
        _LIVE_JOB_NOTES[ui_task_id] = f"failed: 任务执行异常 ({exc})"


@app.get("/api/v1/jobs")
def list_collection_jobs() -> dict[str, Any]:
    with get_session() as session:
        jobs = list(
            session.exec(select(CollectionJob).order_by(CollectionJob.created_at.desc()).limit(12)).all()
        )
    return {
        "live_tasks": [{"task_id": k, "note": v} for k, v in list(_LIVE_JOB_NOTES.items())[-8:]],
        "history": [
            {
                "id": j.id,
                "query_prompt": j.query_prompt,
                "status": j.status,
                "discovered_count": j.discovered_count,
                "viral_passed_count": j.viral_passed_count,
                "analyzed_count": j.analyzed_count,
                "created_at": j.created_at.isoformat() if j.created_at else None,
            }
            for j in jobs
        ],
    }


@app.post("/api/v1/jobs/hunt")
def launch_hunt_job_endpoint(
    background_tasks: BackgroundTasks,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    query = str(payload.get("query") or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="query is required")
    task_id = uuid.uuid4().hex[:10]
    _LIVE_JOB_NOTES[task_id] = f"running: 已排队 ({payload.get('source', 'bilibili')}: {query})"
    background_tasks.add_task(_execute_background_hunt, task_id, "hunt", payload)
    return {"status": "accepted", "task_id": task_id}


@app.post("/api/v1/jobs/ingest-url")
def launch_ingest_url_endpoint(
    background_tasks: BackgroundTasks,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    video_url = str(payload.get("video_url") or "").strip()
    if not video_url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Valid http/https video_url is required")
    task_id = uuid.uuid4().hex[:10]
    _LIVE_JOB_NOTES[task_id] = f"running: 已排队单链入库 ({video_url[:48]})"
    background_tasks.add_task(_execute_background_hunt, task_id, "url", payload)
    return {"status": "accepted", "task_id": task_id}


@app.get("/api/v1/videos-table")
def list_videos_multi_sheet_table() -> list[dict[str, Any]]:
    """Bulk endpoint for Workbench Multi-Sheet Table View (includes segments + verified pure cutouts)."""
    with get_session() as session:
        videos = list(session.exec(select(Video)).all())
        eval_map = {e.video_id: e for e in session.exec(select(ViralEvaluation)).all()}
        ana_map = {a.video_id: a for a in session.exec(select(VideoAnalysis)).all()}
        ent_map = {e.id: e for e in session.exec(select(PromotedEntity)).all()}

        out: list[dict[str, Any]] = []
        for v in videos:
            ev = eval_map.get(v.id)
            ana = ana_map.get(v.id)
            ent = ent_map.get(v.promoted_entity_id) if v.promoted_entity_id else None
            segs = list(
                session.exec(
                    select(VideoSegment).where(VideoSegment.video_id == v.id).order_by(VideoSegment.seq_order)
                ).all()
            )
            assets: list[VideoAsset] = []
            if ent and ent.id:
                assets = [
                    a
                    for a in session.exec(select(VideoAsset).where(VideoAsset.entity_id == ent.id)).all()
                    if getattr(a, "audit_status", "approved") == "approved"
                ]
            if not assets:
                assets = list(
                    session.exec(
                        select(VideoAsset).where(
                            VideoAsset.video_id == v.id, VideoAsset.asset_type == "video_keyframe"
                        )
                    ).all()
                )

            thumbs = []
            for a in assets[:4]:
                best_rel = a.clean_cutout_rel_path or a.local_rel_path
                norm_rel, _, _ = normalize_data_rel_path(best_rel)
                raw_norm, _, _ = normalize_data_rel_path(a.local_rel_path)
                rgba_norm, _, _ = normalize_data_rel_path(a.transparent_png_rel_path) if a.transparent_png_rel_path else (None, None, False)
                if norm_rel:
                    thumbs.append(
                        {
                            "slot": a.asset_slot,
                            "is_cutout": bool(a.clean_cutout_rel_path),
                            "res": "1200×1200 抠图" if a.clean_cutout_rel_path else f"{a.width_px or ''}×{a.height_px or ''}",
                            "url": _media_url_with_mtime(norm_rel),
                            "raw_url": _media_url_with_mtime(raw_norm or norm_rel),
                            "rgba_url": _media_url_with_mtime(rgba_norm) or "",
                            "note": a.audit_reason or a.angle_or_ui_note or a.asset_slot,
                        }
                    )

            vid_norm, _, _ = normalize_data_rel_path(v.local_video_rel_path) if v.local_video_rel_path else (None, None, False)
            kf_first = session.exec(
                select(VideoAsset).where(
                    VideoAsset.video_id == v.id, VideoAsset.asset_type == "video_keyframe"
                )
            ).first()
            poster_norm, _, _ = normalize_data_rel_path(kf_first.local_rel_path) if kf_first else (None, None, False)
            poster_url = f"/media/{poster_norm}" if poster_norm else (thumbs[0]["url"] if thumbs else None)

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
                    "video_stream_url": f"/media/{vid_norm}" if vid_norm else None,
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
                    "segments": [
                        f"{s.start_sec:.1f}-{s.end_sec:.1f}s [{s.segment_role}] {s.visual_description}"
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


@app.get("/api/v1/exports/excel")
def download_excel_export(category: Optional[str] = Query(default=None)) -> FileResponse:
    with get_session() as session:
        xlsx_path = export_videos_to_excel(session, category_filter=category)
    return FileResponse(
        xlsx_path,
        filename=xlsx_path.name,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.post("/api/v1/assets/{asset_id}/audit")
def update_asset_audit_endpoint(
    asset_id: int,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    """Allow 1-click human review override (approve or reject non-product image) directly from Workbench UI."""
    new_status = str(payload.get("audit_status") or "approved")
    reason = str(payload.get("audit_reason") or "人工复核调整")
    with get_session() as session:
        asset = session.get(VideoAsset, asset_id)
        if not asset:
            raise HTTPException(status_code=404, detail="Asset not found")
        asset.audit_status = new_status
        asset.audit_reason = reason
        session.add(asset)
        session.commit()
    return {"status": "ok", "asset_id": asset_id, "audit_status": new_status}


@app.post("/api/v1/videos/{video_id}/remake-kit")
def create_remake_kit_endpoint(video_id: int) -> dict[str, Any]:
    with get_session() as session:
        kit_dir = export_remake_kit(session, video_id)
        if not kit_dir:
            raise HTTPException(status_code=404, detail="Video not found")
    return {"status": "ok", "kit_dir": str(kit_dir)}


@app.post("/api/v1/videos/{video_id}/transcribe")
def transcribe_single_video_endpoint(video_id: int) -> dict[str, Any]:
    """Run Tier-1 Native Subtitle + Tier-2 SenseVoiceSmall Offline ASR & QR scan for a video."""
    from videosearch.db.session import sync_video_fts
    from videosearch.media.asr import align_asr_to_segment_window, transcribe_video_best_effort
    from videosearch.media.qr_scanner import scan_frames_for_qr_and_sun_codes
    from videosearch.scoring.classifier import extract_search_passcodes

    with get_session() as session:
        v = session.get(Video, video_id)
        if not v:
            raise HTTPException(status_code=404, detail="Video not found")
        v_abs = None
        if v.local_video_rel_path:
            _, p_abs, _ = normalize_data_rel_path(v.local_video_rel_path)
            if p_abs and p_abs.is_file():
                v_abs = p_abs

        asr_res = transcribe_video_best_effort(v_abs, source_url=v.source_url, platform=v.platform)
        kf_assets = list(
            session.exec(
                select(VideoAsset).where(VideoAsset.video_id == v.id, VideoAsset.asset_type == "video_keyframe")
            ).all()
        )
        kf_paths = []
        for ka in kf_assets:
            _, kp, _ = normalize_data_rel_path(ka.local_rel_path)
            if kp and kp.is_file():
                kf_paths.append(kp)
        qr_res = scan_frames_for_qr_and_sun_codes(kf_paths) if kf_paths else None

        ana = session.exec(select(VideoAnalysis).where(VideoAnalysis.video_id == v.id)).first()
        if ana and asr_res and asr_res.full_text:
            ana.transcript_full_text = asr_res.full_text
            if asr_res.speech_wpm:
                ana.speech_wpm = asr_res.speech_wpm
            if asr_res.hook_first_3s_text:
                ana.hook_first_3s_desc = f"前3秒实测口播：「{asr_res.hook_first_3s_text[:64]}」"
            codes = json.loads(ana.extracted_search_passcodes_json or "[]")
            for c in extract_search_passcodes(asr_res.full_text):
                if c not in codes:
                    codes.append(c)
            if qr_res:
                for n in [*qr_res.qr_raw_texts, *qr_res.sun_code_notes]:
                    if n not in codes:
                        codes.append(n)
                ana.extracted_qr_urls_json = json.dumps(qr_res.qr_urls, ensure_ascii=False)
            ana.extracted_search_passcodes_json = json.dumps(codes, ensure_ascii=False)
            if asr_res.source not in (ana.model_name or ""):
                ana.model_name = f"{ana.model_name}+{asr_res.source}"
            session.add(ana)

            segs = list(
                session.exec(
                    select(VideoSegment).where(VideoSegment.video_id == v.id).order_by(VideoSegment.seq_order)
                ).all()
            )
            for seg in segs:
                aligned = align_asr_to_segment_window(asr_res, seg.start_sec, seg.end_sec)
                if aligned:
                    seg.dialogue_or_caption = aligned
                    session.add(seg)
            session.commit()
            sync_video_fts(session, v.id)
            session.commit()

        return {
            "status": "ok" if (asr_res and asr_res.full_text) else "empty",
            "asr_source": asr_res.source if asr_res else None,
            "speech_wpm": asr_res.speech_wpm if asr_res else None,
            "hook_first_3s_text": asr_res.hook_first_3s_text if asr_res else None,
            "transcript_full_text": asr_res.full_text if asr_res else None,
            "qr_urls": qr_res.qr_urls if qr_res else [],
        }


@app.get("/api/v1/insights/synthesize")
def get_synthesized_insights_endpoint(
    category: Optional[str] = Query(default=None),
    job_id: Optional[str] = Query(default=None),
    min_tier: str = Query(default="C"),
) -> dict[str, Any]:
    """Synthesizer Agent endpoint returning quantitative Pacing DNA, Top Hooks, 1:N Clusters & Markdown report."""
    from videosearch.agents.synthesizer import synthesize_viral_insights

    with get_session() as session:
        return synthesize_viral_insights(session, category=category or None, job_id=job_id or None, min_tier=min_tier)


@app.post("/api/v1/watch/refresh")
def refresh_watch_72h_endpoint() -> dict[str, Any]:
    """Re-poll 72h dark-horse watch queue and return hourly engagement velocity slope leaderboard."""
    from videosearch.scoring.watch_radar import refresh_watch_72h_queue

    with get_session() as session:
        items = refresh_watch_72h_queue(session)
    return {"status": "ok", "count": len(items), "items": items}


@app.get("/api/v1/health/assets")
def get_asset_health() -> dict[str, Any]:
    """Read-only integrity check across all stored video streams, master 3-views, and App Store UI screenshots."""
    with get_session() as session:
        rep = audit_and_heal_database_assets(session, auto_fix=False)
    return {
        "ok": rep.broken_assets == 0,
        "total_videos": rep.total_videos,
        "valid_video_files": rep.valid_video_files,
        "total_assets": rep.total_assets,
        "valid_assets": rep.valid_assets,
        "healed_assets": rep.healed_assets,
        "broken_assets": rep.broken_assets,
        "complete_3view_entities": rep.complete_3view_entities,
        "total_physical_entities": rep.total_physical_entities,
        "issues": rep.issues,
    }


@app.post("/api/v1/health/verify-assets")
def verify_and_heal_assets_endpoint() -> dict[str, Any]:
    """Run closed-loop binary decode & path self-healing across all database media records."""
    with get_session() as session:
        rep = audit_and_heal_database_assets(session, auto_fix=True)
    return {
        "ok": rep.broken_assets == 0,
        "total_assets": rep.total_assets,
        "valid_assets": rep.valid_assets,
        "healed_assets": rep.healed_assets,
        "broken_assets": rep.broken_assets,
        "complete_3view_entities": rep.complete_3view_entities,
        "total_physical_entities": rep.total_physical_entities,
        "issues": rep.issues,
    }


_EXPLICIT_MEDIA_TYPES: dict[str, str] = {
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".mp4": "video/mp4",
}


@app.get("/media/{rel_path:path}")
def stream_local_media(rel_path: str) -> FileResponse:
    """Serve local MP4 videos (with native HTTP Range 206 support) and verified master original images."""
    _, target, _ = normalize_data_rel_path(rel_path)
    if not target or not target.is_file():
        raise HTTPException(status_code=404, detail="Media asset not found")
    mtype = _EXPLICIT_MEDIA_TYPES.get(target.suffix.lower())
    return FileResponse(target, media_type=mtype)
