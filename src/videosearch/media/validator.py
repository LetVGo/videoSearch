from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image
from sqlmodel import Session, select

from videosearch.config import settings
from videosearch.db.models import PromotedEntity, Video, VideoAsset


@dataclass
class FileValidationResult:
    ok: bool
    normalized_rel_path: Optional[str] = None
    abs_path: Optional[Path] = None
    width: Optional[int] = None
    height: Optional[int] = None
    byte_size: int = 0
    healed_path: bool = False
    error: Optional[str] = None


@dataclass
class AssetAuditReport:
    total_videos: int = 0
    valid_video_files: int = 0
    total_assets: int = 0
    valid_assets: int = 0
    healed_assets: int = 0
    broken_assets: int = 0
    complete_3view_entities: int = 0
    total_physical_entities: int = 0
    issues: list[str] = field(default_factory=list)


def normalize_data_rel_path(raw_path: Optional[str | Path]) -> tuple[Optional[str], Optional[Path], bool]:
    """Resolve a stored relative or absolute media path against `settings.resolved_data_dir`.

    Auto-heals paths that accidentally omitted the `media/` prefix (e.g. `entities/...` -> `media/entities/...`).
    Returns `(normalized_rel_posix, resolved_abs_path, was_healed)`.
    """
    if not raw_path:
        return None, None, False

    data_root = settings.resolved_data_dir.resolve()
    media_root = settings.media_dir.resolve()
    raw_str = str(raw_path).strip().replace("\\", "/")

    p = Path(raw_str)
    if p.is_absolute():
        resolved = p.resolve()
        if resolved.is_relative_to(data_root) and resolved.is_file():
            rel = resolved.relative_to(data_root).as_posix()
            return rel, resolved, (rel != raw_str)
        return None, None, False

    rel_clean = raw_str.lstrip("/")
    # Direct match under `data/` (expected canonical form: `media/entities/...`, `media/videos/...`)
    cand_direct = (data_root / rel_clean).resolve()
    if cand_direct.is_relative_to(data_root) and cand_direct.is_file():
        norm = cand_direct.relative_to(data_root).as_posix()
        return norm, cand_direct, (norm != raw_str)

    # Auto-heal when caller passed path relative to `data/media/` (`entities/...`, `frames/...`, `videos/...`)
    cand_under_media = (media_root / rel_clean).resolve()
    if cand_under_media.is_relative_to(data_root) and cand_under_media.is_file():
        norm = cand_under_media.relative_to(data_root).as_posix()
        return norm, cand_under_media, True

    return None, None, False


def _looks_like_text_error_payload(head_bytes: bytes) -> bool:
    stripped = head_bytes.lstrip()[:64].lower()
    return stripped.startswith((b"<!doctype", b"<html", b"<?xml", b'{"error"', b'{"code"', b"access denied"))


def validate_image_asset_file(
    raw_path: Optional[str | Path],
    min_bytes: int = 800,
    min_dim: int = 80,
    deep_pixel_check: bool = False,
) -> FileValidationResult:
    """Verify image exists under data_dir, is not an HTML/JSON error page, and has valid dimensions.

    When `deep_pixel_check=True` (used on ingestion & explicit repair), also decodes pixels to reject corrupt/blank frames.
    """
    norm_rel, abs_path, healed = normalize_data_rel_path(raw_path)
    if not norm_rel or not abs_path:
        return FileValidationResult(ok=False, error=f"文件不存在或路径越界: {raw_path}")

    try:
        size = abs_path.stat().st_size
    except OSError as exc:
        return FileValidationResult(ok=False, error=f"无法读取文件状态: {exc}")

    if size < min_bytes:
        return FileValidationResult(ok=False, byte_size=size, error=f"文件过小疑似截断 ({size}B < {min_bytes}B)")

    with abs_path.open("rb") as fh:
        head = fh.read(128)
    if _looks_like_text_error_payload(head):
        return FileValidationResult(ok=False, byte_size=size, error="文件内容为HTML/JSON错误页而非真实图片")

    try:
        if deep_pixel_check:
            with Image.open(abs_path) as im_verify:
                im_verify.verify()
        with Image.open(abs_path) as im:
            w, h = im.size
            if w < min_dim or h < min_dim:
                return FileValidationResult(
                    ok=False,
                    byte_size=size,
                    width=w,
                    height=h,
                    error=f"分辨率低于阈值 ({w}x{h} < {min_dim}px)",
                )
            if deep_pixel_check:
                sample = im.convert("RGB").resize((64, 64), Image.Resampling.NEAREST)
                arr = np.asarray(sample, dtype=np.float32)
                if float(np.std(arr)) < 1.0:
                    return FileValidationResult(
                        ok=False,
                        byte_size=size,
                        width=w,
                        height=h,
                        error="纯色空白异常帧 (像素标准差 < 1.0)",
                    )
    except Exception as exc:
        return FileValidationResult(ok=False, byte_size=size, error=f"图像解码损坏: {exc}")

    return FileValidationResult(
        ok=True,
        normalized_rel_path=norm_rel,
        abs_path=abs_path,
        width=w,
        height=h,
        byte_size=size,
        healed_path=healed,
    )


def validate_video_stream_file(raw_path: Optional[str | Path], min_bytes: int = 10_000) -> FileValidationResult:
    """Verify downloaded MP4 stream exists, is non-empty, and is not a disguised HTML/JSON page."""
    norm_rel, abs_path, healed = normalize_data_rel_path(raw_path)
    if not norm_rel or not abs_path:
        return FileValidationResult(ok=False, error=f"视频文件不存在: {raw_path}")

    size = abs_path.stat().st_size
    if size < min_bytes:
        return FileValidationResult(ok=False, byte_size=size, error=f"视频体积过小 ({size}B)")

    head = abs_path.read_bytes()[:128]
    if _looks_like_text_error_payload(head):
        return FileValidationResult(ok=False, byte_size=size, error="视频实为HTML/JSON反爬响应页")

    return FileValidationResult(
        ok=True,
        normalized_rel_path=norm_rel,
        abs_path=abs_path,
        byte_size=size,
        healed_path=healed,
    )


def audit_and_heal_database_assets(session: Session, auto_fix: bool = True) -> AssetAuditReport:
    """Full-database media & 3-view integrity audit with optional path/dimension self-healing."""
    report = AssetAuditReport()

    videos = list(session.exec(select(Video)).all())
    report.total_videos = len(videos)
    for v in videos:
        if not v.local_video_rel_path:
            continue
        vres = validate_video_stream_file(v.local_video_rel_path)
        if vres.ok:
            report.valid_video_files += 1
            if auto_fix and vres.healed_path and vres.normalized_rel_path:
                v.local_video_rel_path = vres.normalized_rel_path
                session.add(v)
        else:
            report.issues.append(f"Video #{v.id} 视频流异常: {vres.error}")

    assets = list(session.exec(select(VideoAsset)).all())
    report.total_assets = len(assets)
    for a in assets:
        res = validate_image_asset_file(a.local_rel_path, deep_pixel_check=auto_fix)
        if res.ok and res.normalized_rel_path:
            report.valid_assets += 1
            changed = False
            if res.healed_path and a.local_rel_path != res.normalized_rel_path:
                report.healed_assets += 1
                if auto_fix:
                    a.local_rel_path = res.normalized_rel_path
                    changed = True
            if auto_fix and (a.width_px != res.width or a.height_px != res.height):
                a.width_px = res.width
                a.height_px = res.height
                changed = True
            if changed:
                session.add(a)
        else:
            report.broken_assets += 1
            report.issues.append(f"Asset #{a.id} (slot={a.asset_slot}, path={a.local_rel_path}): {res.error}")
            if auto_fix:
                # Prune unrecoverable broken asset rows so UI never renders dead links
                session.delete(a)

    if auto_fix:
        session.commit()

    # Check 3-View completeness across all physical_product entities
    phys_entities = list(
        session.exec(select(PromotedEntity).where(PromotedEntity.entity_kind == "physical_product")).all()
    )
    report.total_physical_entities = len(phys_entities)
    for ent in phys_entities:
        ent_assets = list(session.exec(select(VideoAsset).where(VideoAsset.entity_id == ent.id)).all())
        valid_slots = {
            ea.asset_slot
            for ea in ent_assets
            if getattr(ea, "audit_status", "approved") == "approved"
            and validate_image_asset_file(ea.clean_cutout_rel_path or ea.local_rel_path).ok
        }
        if {"front", "side", "back_or_detail"}.issubset(valid_slots):
            report.complete_3view_entities += 1
        else:
            missing = {"front", "side", "back_or_detail"} - valid_slots
            report.issues.append(f"Entity '{ent.canonical_name}' 缺少三视图槽位: {sorted(missing)}")

    return report
