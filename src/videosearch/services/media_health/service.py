from __future__ import annotations

from sqlalchemy.orm import Session

from videosearch.media.validator import (
    AssetAuditReport,
    validate_image_asset_file,
    validate_video_stream_file,
)
from videosearch.repositories.entity_repo import promoted_entity_repo, video_asset_repo
from videosearch.repositories.video_repo import video_repo


def audit_and_heal_database_assets(db: Session, auto_fix: bool = True) -> AssetAuditReport:
    """Service-layer 4-tier binary media & original 3-view integrity check with optional path self-healing."""
    report = AssetAuditReport()

    videos = video_repo.list_all(db)
    report.total_videos = len(videos)
    for v in videos:
        if not v.local_video_rel_path:
            continue
        vres = validate_video_stream_file(v.local_video_rel_path)
        if vres.ok:
            report.valid_video_files += 1
            if auto_fix and vres.healed_path and vres.normalized_rel_path:
                v.local_video_rel_path = vres.normalized_rel_path
        else:
            report.issues.append(f"Video #{v.id} 视频流异常: {vres.error}")

    assets = video_asset_repo.list_all(db)
    report.total_assets = len(assets)
    for a in assets:
        res = validate_image_asset_file(a.local_rel_path, deep_pixel_check=auto_fix)
        if res.ok and res.normalized_rel_path:
            report.valid_assets += 1
            if res.healed_path and a.local_rel_path != res.normalized_rel_path and auto_fix:
                report.healed_assets += 1
                a.local_rel_path = res.normalized_rel_path
            elif res.healed_path and a.local_rel_path != res.normalized_rel_path:
                report.healed_assets += 1
            if auto_fix and (a.width_px != res.width or a.height_px != res.height):
                a.width_px = res.width
                a.height_px = res.height
        else:
            report.broken_assets += 1
            report.issues.append(f"Asset #{a.id} (slot={a.asset_slot}, path={a.local_rel_path}): {res.error}")
            if auto_fix:
                video_asset_repo.delete(db, a)

    if auto_fix:
        db.commit()

    phys_entities = promoted_entity_repo.list_by_kind(db, "physical_product")
    report.total_physical_entities = len(phys_entities)
    for ent in phys_entities:
        if ent.id is None:
            continue
        ent_assets = video_asset_repo.list_by_entity_id(db, ent.id)
        valid_slots = {
            ea.asset_slot
            for ea in ent_assets
            if (ea.audit_status or "approved") == "approved"
            and validate_image_asset_file(ea.local_rel_path).ok
        }
        required = {"front", "side", "back_or_detail"}
        if required.issubset(valid_slots):
            report.complete_3view_entities += 1
        else:
            missing = sorted(required - valid_slots)
            report.issues.append(f"Entity #{ent.id} ({ent.canonical_name}) 缺少三视图槽位: {missing}")

    return report
