from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

import httpx
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from videosearch.core.config import settings
from videosearch.core.database import utc_now
from videosearch.core.rate_limiter import anti_crawl_guard
from videosearch.entities.entity import PromotedEntity
from videosearch.entities.video import Video, VideoAsset
from videosearch.grounding.deep_channels import (
    auto_discover_official_product_url,
    borrow_original_view_from_video_keyframes,
    frame_contains_human_face,
)
from videosearch.grounding.master_image import (
    BROWSER_HEADERS,
    DownloadedMasterImage,
    download_master_image,
    unwrap_master_image_url,
)
from videosearch.grounding.profile_hopper import inspect_url_with_mobile_ua
from videosearch.grounding.three_view_hunter import build_three_view_pack_from_web
from videosearch.media.validator import validate_image_asset_file
from videosearch.repositories.entity_repo import creator_repo, promoted_entity_repo, video_asset_repo
from videosearch.repositories.video_repo import video_repo

ITUNES_SEARCH_API = "https://itunes.apple.com/search"

AuditStatusLiteral = Literal["approved", "rejected_non_product", "rejected_clutter", "pending_audit"]
AngleLiteral = Literal["front", "side", "back", "top", "isometric", "detail", "real_shot", "non_product"]


class SingleImageAuditDecision(BaseModel):
    asset_id: int
    is_target_product: bool = True
    audit_status: AuditStatusLiteral = "approved"
    detected_angle: AngleLiteral = "front"
    recommended_slot: Optional[str] = Field(
        default=None, description="front | side | back_or_detail | real_shot | rejected"
    )
    audit_reason: str = ""


class EntityGalleryAuditPayload(BaseModel):
    entity_id: int
    product_name: str
    decisions: list[SingleImageAuditDecision]


@dataclass
class AppStoreMatch:
    track_id: int
    app_name: str
    bundle_id: str
    developer_name: str
    store_url: str
    seller_official_url: Optional[str]
    rating_display: str
    icon_1024_url: str
    screenshot_urls: list[str]


def _slugify_key(*parts: str) -> str:
    joined = ":".join(p.strip().lower() for p in parts if p and p.strip())
    return re.sub(r"[^a-z0-9\u4e00-\u9fff:._-]+", "-", joined)[:120]


def search_apple_app_store(term: str, country: str = "cn", limit: int = 3) -> Optional[AppStoreMatch]:
    if not term.strip():
        return None
    try:
        anti_crawl_guard.acquire("itunes.apple.com")
        proxy = settings.get_outbound_proxy(ITUNES_SEARCH_API)
        with httpx.Client(timeout=15.0, headers=BROWSER_HEADERS, proxy=proxy) as client:
            resp = client.get(
                ITUNES_SEARCH_API,
                params={"term": term.strip(), "entity": "software", "country": country, "limit": limit},
            )
            if resp.status_code != 200:
                return None
            results = resp.json().get("results") or []
            if not results and country == "cn":
                resp2 = client.get(
                    ITUNES_SEARCH_API,
                    params={"term": term.strip(), "entity": "software", "country": "us", "limit": limit},
                )
                results = resp2.json().get("results") or [] if resp2.status_code == 200 else []
    except Exception:
        return None

    if not results:
        return None
    top = results[0]
    raw_icon = str(top.get("artworkUrl512") or top.get("artworkUrl100") or "")
    icon_1024 = unwrap_master_image_url(raw_icon) if raw_icon else ""
    screens = [str(u) for u in (top.get("screenshotUrls") or []) if u]
    rating = top.get("averageUserRating")
    rating_cnt = top.get("userRatingCount")
    rating_txt = f"App Store {rating:.1f}★ ({rating_cnt}评)" if rating else "App Store 已上架"

    return AppStoreMatch(
        track_id=int(top.get("trackId") or 0),
        app_name=str(top.get("trackName") or term).strip(),
        bundle_id=str(top.get("bundleId") or ""),
        developer_name=str(top.get("sellerName") or top.get("artistName") or ""),
        store_url=str(top.get("trackViewUrl") or ""),
        seller_official_url=str(top.get("sellerUrl") or "") or None,
        rating_display=rating_txt,
        icon_1024_url=icon_1024,
        screenshot_urls=screens,
    )


def ground_app_entity(
    db: Session,
    video: Video,
    app_search_term: str,
    country: str = "cn",
    evidence_note: str = "官方 App Store iTunes API 精确锁定",
    is_short_drama_carrier: bool = False,
    drama_title_override: Optional[str] = None,
) -> Optional[PromotedEntity]:
    match = search_apple_app_store(app_search_term, country=country)
    if not match:
        return None

    if is_short_drama_carrier and drama_title_override:
        ent_key = _slugify_key("drama", match.app_name, drama_title_override)
        ent_kind = "short_drama_series"
        canon_name = drama_title_override
        pack_mode = "drama_poster_and_stills"
    else:
        ent_key = _slugify_key("app", country, match.bundle_id or match.app_name)
        ent_kind = "software_app"
        canon_name = match.app_name
        pack_mode = "app_icon_screens_and_h5"

    entity = promoted_entity_repo.get_by_key(db, ent_key)
    evidence_list = [evidence_note, f"BundleID: {match.bundle_id}", f"Store: {match.store_url}"]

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
        promoted_entity_repo.add(db, entity)
        db.flush()

        slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", ent_key)
        icon_dl = download_master_image(match.icon_1024_url, slug, prefix="app_icon_1024", min_dim=128)
        if icon_dl:
            video_asset_repo.add(
                db,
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
                ),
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
                video_asset_repo.add(
                    db,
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
                    ),
                )

    video.promoted_entity_id = entity.id
    db.commit()
    return entity


def ground_physical_product_from_url(
    db: Session,
    video: Video,
    product_or_profile_url: str,
    evidence_note: str = "卖家官网/落地页穿透核验",
) -> Optional[PromotedEntity]:
    """Resolve physical product SKU and save 100% unmodified authentic original 3-views & real-shots (zero cutout)."""
    target_url = product_or_profile_url
    hop = inspect_url_with_mobile_ua(product_or_profile_url, keyword_hints=video.title.split()[:4])
    if hop:
        if hop.detected_kind == "app_store" and hop.app_store_url:
            return ground_app_entity(db, video, video.title[:24], evidence_note="落地页直跳应用商店")
        if hop.detected_kind == "aggregator" and hop.matched_outbound_urls:
            target_url = hop.matched_outbound_urls[0]
        elif hop.detected_kind == "h5_lead_form":
            ent_key = _slugify_key("h5", hop.page_title or "lead", hop.final_url[:40])
            entity = promoted_entity_repo.get_by_key(db, ent_key)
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
                promoted_entity_repo.add(db, entity)
                db.flush()
            video.promoted_entity_id = entity.id
            db.commit()
            return entity

    temp_slug = f"vid_{video.id or 'new'}_sku"
    pack = build_three_view_pack_from_web(target_url, entity_slug=temp_slug)
    if not pack:
        return None

    prod = pack.product
    ent_key = _slugify_key("sku", prod.brand or "generic", prod.sku_or_model or prod.name)
    entity = promoted_entity_repo.get_by_key(db, ent_key)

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
        promoted_entity_repo.add(db, entity)
        db.flush()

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
                video_asset_repo.add(
                    db,
                    VideoAsset(
                        video_id=video.id,
                        entity_id=entity.id,
                        asset_type="three_view_orig",
                        asset_slot=slot_code,
                        provenance=prov,
                        original_source_url=dl_img.final_source_url,
                        width_px=vres.width or dl_img.width,
                        height_px=vres.height or dl_img.height,
                        angle_or_ui_note=f"{label} · {vres.width or dl_img.width}x{vres.height or dl_img.height}",
                        local_rel_path=vres.normalized_rel_path,
                    ),
                )

        for r_idx, real_dl in enumerate(pack.real_shot_imgs, start=1):
            vres = validate_image_asset_file(real_dl.rel_path)
            if not vres.ok or not vres.normalized_rel_path:
                continue
            video_asset_repo.add(
                db,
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
                ),
            )
    else:
        entity.updated_at = utc_now()

    if video.creator_id:
        creator = creator_repo.get_by_id(db, video.creator_id)
        if creator and not creator.bio_official_site_url:
            creator.bio_official_site_url = prod.source_url

    video.promoted_entity_id = entity.id
    db.commit()

    # Channel 5 Fallback: Fill missing 3-view slots using sharpest face-free original keyframes (no cutout)
    if entity.id is not None:
        existing_slots = {
            a.asset_slot
            for a in video_asset_repo.list_by_entity_id(db, entity.id)
            if (a.audit_status or "approved") == "approved"
        }
        missing_3view = [s for s in ("front", "side", "back_or_detail") if s not in existing_slots]
        if missing_3view:
            sibling_vids = [
                v_row.id
                for v_row in video_repo.list_siblings_by_entity(db, entity.id)
                if v_row.id is not None
            ]
            if video.id and video.id not in sibling_vids:
                sibling_vids.insert(0, video.id)
            kf_assets = video_asset_repo.list_by_video_ids(db, sibling_vids, asset_type="video_keyframe")
            clean_kf_paths: list[Path] = []
            for ka in kf_assets:
                p = (settings.resolved_data_dir / ka.local_rel_path).resolve()
                if p.is_file() and not frame_contains_human_face(p):
                    clean_kf_paths.append(p)
                if len(clean_kf_paths) >= len(missing_3view):
                    break

            for fill_slot, kf_p in zip(missing_3view, clean_kf_paths):
                fb_dl = borrow_original_view_from_video_keyframes([kf_p], entity_slug=temp_slug)
                if fb_dl:
                    vres = validate_image_asset_file(fb_dl.rel_path)
                    if vres.ok and vres.normalized_rel_path:
                        video_asset_repo.add(
                            db,
                            VideoAsset(
                                video_id=video.id,
                                entity_id=entity.id,
                                asset_type="three_view_orig",
                                asset_slot=fill_slot,
                                provenance="video_lossless_frame",
                                original_source_url=fb_dl.final_source_url,
                                width_px=vres.width,
                                height_px=vres.height,
                                angle_or_ui_note=f"视频无损高清实物原帧补缺 ({fill_slot}) · {vres.width}x{vres.height}",
                                local_rel_path=vres.normalized_rel_path,
                            ),
                        )
            db.commit()

    return entity


def ground_physical_product_by_query(
    db: Session,
    video: Video,
    product_query: str,
    brand_hint: Optional[str] = None,
) -> Optional[PromotedEntity]:
    discovered_url = auto_discover_official_product_url(product_query, brand_hint=brand_hint)
    if not discovered_url:
        return None
    return ground_physical_product_from_url(
        db,
        video,
        discovered_url,
        evidence_note=f"视频型号词『{brand_hint or ''} {product_query}』自动搜出品牌官网直链 -> {discovered_url}",
    )


def update_asset_audit_status(
    db: Session,
    asset_id: int,
    audit_status: str,
    audit_reason: str = "人工筛选调整",
) -> Optional[VideoAsset]:
    asset = video_asset_repo.get_by_id(db, asset_id)
    if not asset:
        return None
    asset.audit_status = audit_status
    asset.audit_reason = audit_reason
    db.commit()
    return asset


def build_entity_audit_contact_sheet(
    db: Session,
    entity_id: int,
    out_path: Optional[Path] = None,
) -> Optional[Path]:
    """Render candidate original-image grid for VLM/human non-product clutter screening (no cutout modification)."""
    ent = promoted_entity_repo.get_by_id(db, entity_id)
    if not ent:
        return None
    assets = video_asset_repo.list_by_entity_id(db, entity_id)
    valid_items: list[tuple[VideoAsset, Path]] = []
    for a in assets:
        p = (settings.resolved_data_dir / a.local_rel_path).resolve()
        if p.is_file():
            valid_items.append((a, p))
    if not valid_items:
        return None

    cols = min(3, len(valid_items))
    rows = (len(valid_items) + cols - 1) // cols
    tile_w, tile_h = 420, 440
    box_size = 360

    canvas = Image.new("RGB", (cols * tile_w, rows * tile_h), (241, 242, 249))
    draw = ImageDraw.Draw(canvas)
    for idx, (asset, img_path) in enumerate(valid_items):
        r, c = divmod(idx, cols)
        ox, oy = c * tile_w, r * tile_h
        header = f"Asset #{asset.id} | slot={asset.asset_slot} | {img_path.name[:24]}"
        draw.rectangle([ox + 8, oy + 8, ox + tile_w - 8, oy + 36], fill=(68, 62, 247))
        draw.text((ox + 16, oy + 15), header, fill=(255, 255, 255))
        ix0, iy0 = ox + 30, oy + 52
        with Image.open(img_path) as im:
            im_rgb = im.convert("RGB")
            im_rgb.thumbnail((box_size, box_size), Image.Resampling.LANCZOS)
        bg = Image.new("RGB", (box_size, box_size), (255, 255, 255))
        bg.paste(im_rgb, ((box_size - im_rgb.width) // 2, (box_size - im_rgb.height) // 2))
        canvas.paste(bg, (ix0, iy0))

    if out_path is None:
        audit_dir = settings.media_dir / "audits"
        audit_dir.mkdir(parents=True, exist_ok=True)
        out_path = audit_dir / f"entity_{entity_id}_audit_sheet.jpg"
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, format="JPEG", quality=90)
    return out_path


def apply_entity_gallery_audit(db: Session, payload: EntityGalleryAuditPayload) -> dict[str, int]:
    """Apply VLM/human non-product image screening while preserving 100% unmodified original images."""
    approved_cnt = 0
    rejected_cnt = 0
    for dec in payload.decisions:
        asset = video_asset_repo.get_by_id(db, dec.asset_id)
        if not asset or asset.entity_id != payload.entity_id:
            continue
        asset.detected_angle = dec.detected_angle
        asset.audit_reason = dec.audit_reason
        if not dec.is_target_product or dec.audit_status.startswith("rejected") or dec.recommended_slot == "rejected":
            asset.audit_status = (
                dec.audit_status if dec.audit_status.startswith("rejected") else "rejected_non_product"
            )
            rejected_cnt += 1
        else:
            asset.audit_status = "approved"
            if dec.recommended_slot in ("front", "side", "back_or_detail", "real_shot"):
                asset.asset_slot = dec.recommended_slot
                asset.asset_type = "real_shot_orig" if dec.recommended_slot == "real_shot" else "three_view_orig"
            approved_cnt += 1
    db.commit()
    return {"approved": approved_cnt, "rejected": rejected_cnt}


def try_audit_entity_via_external_vlm(db: Session, entity_id: int) -> Optional[EntityGalleryAuditPayload]:
    if not settings.vlm_api_key:
        return None
    ent = promoted_entity_repo.get_by_id(db, entity_id)
    if not ent:
        return None
    sheet_path = build_entity_audit_contact_sheet(db, entity_id)
    if not sheet_path or not sheet_path.is_file():
        return None
    asset_ids = [a.id for a in video_asset_repo.list_by_entity_id(db, entity_id) if a.id is not None]
    b64 = base64.b64encode(sheet_path.read_bytes()).decode("ascii")
    prompt = (
        f"请审核候选商品原图网格（目标商品：{ent.canonical_name}，Asset IDs: {asset_ids}），返回 JSON（匹配 EntityGalleryAuditPayload）："
        "若图片不含目标商品本体（如纯人物发质对比、无关挂件、纯参数文字表），设 is_target_product=false, audit_status='rejected_non_product'；"
        "若包含目标商品，标注真实视角 detected_angle 与 recommended_slot (front/side/back_or_detail/real_shot)。"
    )
    try:
        endpoint = settings.vlm_base_url.rstrip("/") + "/chat/completions"
        resp = httpx.post(
            endpoint,
            headers={"Authorization": f"Bearer {settings.vlm_api_key}", "Content-Type": "application/json"},
            json={
                "model": settings.vlm_model,
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                        ],
                    }
                ],
                "temperature": 0.1,
            },
            timeout=60.0,
        )
        if resp.status_code != 200:
            return None
        return EntityGalleryAuditPayload.model_validate_json(resp.json()["choices"][0]["message"]["content"])
    except Exception:
        return None
