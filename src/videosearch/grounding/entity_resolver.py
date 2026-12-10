from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional

import httpx
from sqlmodel import Session, select

from videosearch.db.models import Creator, PromotedEntity, Video, VideoAsset, utc_now
from videosearch.grounding.master_image import DownloadedMasterImage, download_master_image
from videosearch.grounding.profile_hopper import inspect_url_with_mobile_ua
from videosearch.grounding.three_view_hunter import build_three_view_pack_from_web
from videosearch.media.validator import validate_image_asset_file


@dataclass
class AppStoreMatch:
    track_id: str
    app_name: str
    bundle_id: str
    developer_name: str
    store_url: str
    seller_official_url: Optional[str]
    icon_1024_url: str
    screenshot_urls: list[str] = field(default_factory=list)
    rating_display: Optional[str] = None
    description: str = ""


def lookup_apple_app_store(
    term: str,
    country: str = "cn",
    limit: int = 3,
) -> Optional[AppStoreMatch]:
    """Official zero-key Apple iTunes Search API lookup for 1024px App Icons & uncompressed Store UI Screenshots."""
    q = term.strip()
    if not q:
        return None
    api_url = "https://itunes.apple.com/search"
    params = {"term": q, "entity": "software", "country": country, "limit": str(limit)}
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            resp = client.get(api_url, params=params)
            if resp.status_code != 200:
                return None
            results = resp.json().get("results") or []
    except Exception:
        return None

    if not results:
        return None

    top = results[0]
    raw_icon = str(top.get("artworkUrl512") or top.get("artworkUrl100") or "")
    icon_1024 = re.sub(r"/\d+x\d+bb\.(?:jpg|png|webp)$", "/1024x1024bb.png", raw_icon)
    screens = [str(u) for u in (top.get("screenshotUrls") or []) if u][:5]
    rating = top.get("averageUserRating")
    rating_cnt = top.get("userRatingCount")
    price = top.get("formattedPrice") or "免费"
    rating_disp = f"{price} · 评分 {rating:.1f} ({rating_cnt})" if rating else price

    return AppStoreMatch(
        track_id=str(top.get("trackId") or ""),
        app_name=str(top.get("trackName") or q),
        bundle_id=str(top.get("bundleId") or ""),
        developer_name=str(top.get("sellerName") or top.get("artistName") or ""),
        store_url=str(top.get("trackViewUrl") or ""),
        seller_official_url=str(top.get("sellerUrl") or "") or None,
        icon_1024_url=icon_1024,
        screenshot_urls=screens,
        rating_display=rating_disp,
        description=str(top.get("description") or "")[:500],
    )


def _slugify_key(prefix: str, vendor: str, name: str) -> str:
    raw = f"{prefix}:{vendor}:{name}".lower()
    cleaned = re.sub(r"[^a-z0-9\u4e00-\u9fff:]+", "-", raw).strip("-")
    return cleaned[:96]


def ground_app_entity(
    session: Session,
    video: Video,
    app_search_term: str,
    country: str = "cn",
    evidence_note: str = "App Store 官方检索匹配",
    is_short_drama_carrier: bool = False,
    drama_title_override: Optional[str] = None,
) -> Optional[PromotedEntity]:
    """Resolve a Finance Microloan App, Tool App, or Short Drama Host App + download 1024px Icon & UI Screenshots."""
    match = lookup_apple_app_store(app_search_term, country=country)
    if not match and country == "cn":
        match = lookup_apple_app_store(app_search_term, country="us")
    if not match:
        return None

    if is_short_drama_carrier and drama_title_override:
        ent_key = _slugify_key("drama", match.app_name, drama_title_override)
        ent_kind = "short_drama_series"
        pack_mode = "drama_poster_and_stills"
        canon_name = drama_title_override
    else:
        ent_key = f"app:{country}:{match.bundle_id or match.track_id}".lower()
        ent_kind = "software_app"
        pack_mode = "app_icon_screens_and_h5"
        canon_name = match.app_name

    entity = session.exec(
        select(PromotedEntity).where(PromotedEntity.entity_key == ent_key)
    ).first()

    evidence_list = [
        evidence_note,
        f"Apple iTunes 官方元数据核验: bundleId={match.bundle_id}, 开发者={match.developer_name}",
    ]

    if not entity:
        entity = PromotedEntity(
            entity_key=ent_key,
            entity_kind=ent_kind,
            canonical_name=canon_name,
            brand_or_developer=match.developer_name,
            model_or_bundle_id=match.bundle_id,
            seller_price_display=match.rating_display,
            official_site_url=match.seller_official_url,
            primary_store_url=match.store_url,
            asset_pack_mode=pack_mode,
            match_level="exact_match",
            grounding_confidence=0.95,
            evidence_chain_json=json.dumps(evidence_list, ensure_ascii=False),
        )
        session.add(entity)
        session.flush()

        # Download master 1024x1024 App Icon + Top 3 Official Internal Store Screenshots ONCE per entity!
        slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", ent_key)
        icon_dl = download_master_image(match.icon_1024_url, slug, prefix="app_icon_1024", min_dim=128)
        if icon_dl:
            session.add(
                VideoAsset(
                    video_id=video.id,
                    entity_id=entity.id,
                    asset_type="app_icon",
                    asset_slot="icon_1024",
                    provenance="app_store_orig",
                    original_source_url=icon_dl.final_source_url,
                    width_px=icon_dl.width,
                    height_px=icon_dl.height,
                    angle_or_ui_note=f"{match.app_name} 官方高清图标 ({icon_dl.width}x{icon_dl.height})",
                    local_rel_path=icon_dl.rel_path,
                )
            )

        for idx, sc_url in enumerate(match.screenshot_urls[:3], start=1):
            sc_dl = download_master_image(sc_url, slug, prefix=f"app_screen_{idx:02d}", min_dim=240)
            if sc_dl:
                slot = "poster" if (is_short_drama_carrier and idx == 1) else "store_screen"
                atype = "drama_poster" if (is_short_drama_carrier and idx == 1) else "app_ui_screen"
                note = (
                    f"{canon_name} 剧场主视觉海报/推荐页 ({sc_dl.width}x{sc_dl.height})"
                    if (is_short_drama_carrier and idx == 1)
                    else f"{match.app_name} 商店官方内部页面 #{idx} ({sc_dl.width}x{sc_dl.height})"
                )
                session.add(
                    VideoAsset(
                        video_id=video.id,
                        entity_id=entity.id,
                        asset_type=atype,
                        asset_slot=slot,
                        provenance="app_store_orig",
                        original_source_url=sc_dl.final_source_url,
                        width_px=sc_dl.width,
                        height_px=sc_dl.height,
                        angle_or_ui_note=note,
                        local_rel_path=sc_dl.rel_path,
                    )
                )

    video.promoted_entity_id = entity.id
    session.add(video)
    session.commit()
    session.refresh(entity)
    return entity


def ground_physical_product_from_url(
    session: Session,
    video: Video,
    product_or_profile_url: str,
    evidence_note: str = "卖家官网/落地页穿透核验",
) -> Optional[PromotedEntity]:
    """Hop through profile/Linktree if needed, extract official product & master 3-view + real-shot originals."""
    target_url = product_or_profile_url
    hop = inspect_url_with_mobile_ua(product_or_profile_url, keyword_hints=video.title.split()[:4])
    if hop:
        if hop.detected_kind == "app_store" and hop.app_store_url:
            return ground_app_entity(session, video, video.title[:24], evidence_note="落地页直跳应用商店")
        if hop.detected_kind == "aggregator" and hop.matched_outbound_urls:
            target_url = hop.matched_outbound_urls[0]
        elif hop.detected_kind == "h5_lead_form":
            ent_key = _slugify_key("h5", hop.page_title or "lead", hop.final_url[:40])
            entity = session.exec(select(PromotedEntity).where(PromotedEntity.entity_key == ent_key)).first()
            if not entity:
                entity = PromotedEntity(
                    entity_key=ent_key,
                    entity_kind="h5_lead_form",
                    canonical_name=hop.page_title or "移动端 H5 测额/留资落地页",
                    official_site_url=hop.final_url,
                    asset_pack_mode="app_icon_screens_and_h5",
                    match_level="exact_match",
                    grounding_confidence=0.90,
                    evidence_chain_json=json.dumps(
                        [evidence_note, f"移动端 UA 检出留资表单字段: {', '.join(hop.h5_form_fields)}"],
                        ensure_ascii=False,
                    ),
                )
                session.add(entity)
                session.flush()
            video.promoted_entity_id = entity.id
            session.add(video)
            session.commit()
            session.refresh(entity)
            return entity

    temp_slug = f"vid_{video.id or 'new'}_sku"
    pack = build_three_view_pack_from_web(target_url, entity_slug=temp_slug)
    if not pack:
        return None

    prod = pack.product
    ent_key = _slugify_key("sku", prod.brand or "generic", prod.sku_or_model or prod.name)
    entity = session.exec(select(PromotedEntity).where(PromotedEntity.entity_key == ent_key)).first()

    evidences = [
        evidence_note,
        f"网页反脆弱提取层: {prod.extraction_tier} (短路层级: {pack.short_circuited_at})",
        f"源页面: {prod.source_url}",
    ]

    if not entity:
        entity = PromotedEntity(
            entity_key=ent_key,
            entity_kind="physical_product",
            canonical_name=prod.name,
            brand_or_developer=prod.brand,
            model_or_bundle_id=prod.sku_or_model,
            seller_price_display=prod.price_display,
            official_site_url=prod.source_url,
            asset_pack_mode="product_3view_and_realshot",
            match_level="exact_match",
            grounding_confidence=0.93 if prod.extraction_tier in ("shopify_json", "schema_json_ld") else 0.82,
            evidence_chain_json=json.dumps(evidences, ensure_ascii=False),
        )
        session.add(entity)
        session.flush()

        prov = "shopify_json_orig" if prod.extraction_tier == "shopify_json" else "official_site_orig"
        slot_pairs: list[tuple[str, str, Optional[DownloadedMasterImage]]] = [
            ("front", "正视母版原图 (Front)", pack.front_img),
            ("side", "侧视/45°母版原图 (Side)", pack.side_img),
            ("back_or_detail", "背视/细节结构原图 (Back/Detail)", pack.back_or_detail_img),
        ]
        for slot_code, label, dl_img in slot_pairs:
            if dl_img:
                vres = validate_image_asset_file(dl_img.rel_path)
                if not vres.ok or not vres.normalized_rel_path:
                    continue
                session.add(
                    VideoAsset(
                        video_id=video.id,
                        entity_id=entity.id,
                        asset_type="three_view_orig",
                        asset_slot=slot_code,
                        provenance=prov,
                        original_source_url=dl_img.final_source_url,
                        width_px=vres.width or dl_img.width,
                        height_px=vres.height or dl_img.height,
                        angle_or_ui_note=f"{label} · {vres.width or dl_img.width}x{vres.height or dl_img.height} (白底纯度 {dl_img.border_whiteness:.2f})",
                        local_rel_path=vres.normalized_rel_path,
                    )
                )

        for r_idx, real_dl in enumerate(pack.real_shot_imgs, start=1):
            vres = validate_image_asset_file(real_dl.rel_path)
            if not vres.ok or not vres.normalized_rel_path:
                continue
            session.add(
                VideoAsset(
                    video_id=video.id,
                    entity_id=entity.id,
                    asset_type="real_shot_orig",
                    asset_slot="real_shot",
                    provenance=prov,
                    original_source_url=real_dl.final_source_url,
                    width_px=vres.width or real_dl.width,
                    height_px=vres.height or real_dl.height,
                    angle_or_ui_note=f"卖家官网场景实拍原图 #{r_idx} · {vres.width or real_dl.width}x{vres.height or real_dl.height}",
                    local_rel_path=vres.normalized_rel_path,
                )
            )
    else:
        entity.updated_at = utc_now()
        session.add(entity)

    # Also update creator bio_official_site_url if video has creator
    if video.creator_id:
        creator = session.get(Creator, video.creator_id)
        if creator and not creator.bio_official_site_url:
            creator.bio_official_site_url = prod.source_url
            session.add(creator)

    video.promoted_entity_id = entity.id
    session.add(video)
    session.commit()
    session.refresh(entity)

    # Channel 5 Fallback: Cross-video sibling entity puzzle + face-filtered sharp keyframe cutout
    existing_slots = {
        a.asset_slot
        for a in session.exec(select(VideoAsset).where(VideoAsset.entity_id == entity.id)).all()
        if getattr(a, "audit_status", "approved") == "approved"
    }
    missing_3view = [s for s in ("front", "side", "back_or_detail") if s not in existing_slots]
    if missing_3view and entity.id:
        from videosearch.config import settings
        from videosearch.grounding.deep_channels import (
            borrow_cutout_view_from_video_keyframes,
            frame_contains_human_face,
        )

        sibling_vid_ids = [
            v_row.id
            for v_row in session.exec(select(Video).where(Video.promoted_entity_id == entity.id)).all()
            if v_row.id is not None
        ]
        if video.id and video.id not in sibling_vid_ids:
            sibling_vid_ids.insert(0, video.id)

        kf_assets = list(
            session.exec(
                select(VideoAsset)
                .where(VideoAsset.video_id.in_(sibling_vid_ids), VideoAsset.asset_type == "video_keyframe")
                .order_by(VideoAsset.sharpness_score.desc())
            ).all()
        )
        clean_kf_paths = []
        for ka in kf_assets:
            p = (settings.resolved_data_dir / ka.local_rel_path).resolve()
            if p.is_file() and not frame_contains_human_face(p):
                clean_kf_paths.append(p)
            if len(clean_kf_paths) >= len(missing_3view):
                break

        for fill_slot, kf_p in zip(missing_3view, clean_kf_paths):
            fb_dl = borrow_cutout_view_from_video_keyframes([kf_p], entity_slug=temp_slug)
            if fb_dl:
                vres = validate_image_asset_file(fb_dl.rel_path)
                if vres.ok and vres.normalized_rel_path:
                    session.add(
                        VideoAsset(
                            video_id=video.id,
                            entity_id=entity.id,
                            asset_type="three_view_orig",
                            asset_slot=fill_slot,
                            provenance="video_lossless_frame",
                            original_source_url=fb_dl.final_source_url,
                            width_px=vres.width,
                            height_px=vres.height,
                            angle_or_ui_note=f"同商品跨视频去人脸高清帧抠图补缺 ({fill_slot}) · {vres.width}x{vres.height}",
                            local_rel_path=vres.normalized_rel_path,
                            clean_cutout_rel_path=vres.normalized_rel_path,
                        )
                    )
        session.commit()

    return entity


def ground_physical_product_by_query(
    session: Session,
    video: Video,
    product_query: str,
    brand_hint: Optional[str] = None,
) -> Optional[PromotedEntity]:
    """Auto-search official brand product page from video OCR/model clue, then run full 3-view + cutout grounding."""
    from videosearch.grounding.deep_channels import auto_discover_official_product_url

    discovered_url = auto_discover_official_product_url(product_query, brand_hint=brand_hint)
    if not discovered_url:
        return None
    return ground_physical_product_from_url(
        session,
        video,
        discovered_url,
        evidence_note=f"视频型号词『{brand_hint or ''} {product_query}』自动搜出品牌官网直链 -> {discovered_url}",
    )
