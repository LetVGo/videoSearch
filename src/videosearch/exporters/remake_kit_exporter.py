from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from videosearch.config import settings
from videosearch.db.models import (
    PromotedEntity,
    Video,
    VideoAnalysis,
    VideoAsset,
    VideoSegment,
    ViralEvaluation,
)


def export_remake_kit(session: Session, video_id: int) -> Optional[Path]:
    """Package master original images (3-Views / 1024px App Icon + UI / Poster) + storyboard JSON/MD for AI remake."""
    video = session.get(Video, video_id)
    if not video:
        return None
    analysis = session.exec(select(VideoAnalysis).where(VideoAnalysis.video_id == video.id)).first()
    ev = session.exec(select(ViralEvaluation).where(ViralEvaluation.video_id == video.id)).first()
    segments = list(
        session.exec(
            select(VideoSegment).where(VideoSegment.video_id == video.id).order_by(VideoSegment.seq_order)
        ).all()
    )
    entity = session.get(PromotedEntity, video.promoted_entity_id) if video.promoted_entity_id else None

    safe_name = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff_-]+", "_", video.title)[:36].strip("_")
    kit_dir = settings.exports_dir / "remake_kits" / f"vid_{video.id}_{safe_name}"
    assets_out = kit_dir / "master_assets"
    assets_out.mkdir(parents=True, exist_ok=True)

    # Copy entity master originals + sharpest video keyframes
    assets: list[VideoAsset] = []
    if entity and entity.id:
        assets.extend(session.exec(select(VideoAsset).where(VideoAsset.entity_id == entity.id)).all())
    assets.extend(
        session.exec(
            select(VideoAsset).where(
                VideoAsset.video_id == video.id,
                VideoAsset.asset_type.in_(["video_keyframe", "contact_sheet"]),
            )
        ).all()
    )

    copied_manifest = []
    for idx, a in enumerate(assets, start=1):
        if getattr(a, "audit_status", "approved") != "approved":
            continue
        # Prefer pure isolated product cutout (white-bg + transparent RGBA PNG) when available
        preferred_rel = a.clean_cutout_rel_path or a.local_rel_path
        src = settings.resolved_data_dir / preferred_rel
        if src.is_file():
            dst_name = f"{idx:02d}_{a.asset_slot}_{src.name}"
            shutil.copy2(src, assets_out / dst_name)
            entry = {
                "file": f"master_assets/{dst_name}",
                "asset_type": a.asset_type,
                "slot": a.asset_slot,
                "provenance": a.provenance,
                "is_pure_cutout": bool(a.clean_cutout_rel_path),
                "resolution": f"{a.width_px}x{a.height_px}" if a.width_px else None,
                "note": a.audit_reason or a.angle_or_ui_note,
            }
            if a.transparent_png_rel_path:
                rgba_src = settings.resolved_data_dir / a.transparent_png_rel_path
                if rgba_src.is_file():
                    rgba_dst = f"{idx:02d}_{a.asset_slot}_transparent_rgba.png"
                    shutil.copy2(rgba_src, assets_out / rgba_dst)
                    entry["transparent_rgba_file"] = f"master_assets/{rgba_dst}"
            copied_manifest.append(entry)

    storyboard = {
        "video_id": video.id,
        "reference_title": video.title,
        "source_url": video.source_url,
        "viral_tier": ev.viral_tier if ev else None,
        "viral_score": ev.viral_score if ev else None,
        "pacing_dna": {
            "duration_sec": video.duration_sec,
            "cuts_first_3s": video.cuts_first_3s,
            "avg_shot_len_sec": video.avg_shot_len_sec,
            "opening_audio_peak_db": video.opening_audio_peak_db,
            "speech_wpm": analysis.speech_wpm if analysis else None,
            "bgm_title": video.bgm_title,
        },
        "promoted_entity": (
            {
                "entity_kind": entity.entity_kind,
                "canonical_name": entity.canonical_name,
                "brand_or_developer": entity.brand_or_developer,
                "model_or_bundle_id": entity.model_or_bundle_id,
                "official_site_url": entity.official_site_url,
                "primary_store_url": entity.primary_store_url,
            }
            if entity
            else None
        ),
        "viral_formula": analysis.viral_formula if analysis else None,
        "hook_first_3s_desc": analysis.hook_first_3s_desc if analysis else None,
        "transcript_full_text": analysis.transcript_full_text if analysis else None,
        "extracted_qr_urls": json.loads(analysis.extracted_qr_urls_json or "[]") if analysis else [],
        "extracted_search_passcodes": json.loads(analysis.extracted_search_passcodes_json or "[]") if analysis else [],
        "compliance_warnings": json.loads(analysis.compliance_flags_json or "[]") if analysis else [],
        "segments": [
            {
                "seq": s.seq_order,
                "start_sec": s.start_sec,
                "end_sec": s.end_sec,
                "role": s.segment_role,
                "visual_direction": s.visual_description,
                "script_line": s.dialogue_or_caption,
            }
            for s in segments
        ],
        "master_assets": copied_manifest,
    }

    (kit_dir / "storyboard.json").write_text(
        json.dumps(storyboard, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    md_lines = [
        f"# 爆款二创生产包 (Remake Kit)：{video.title}",
        "",
        f"- **爆款评级**：{ev.viral_tier if ev else '-'} 级 ({ev.viral_score if ev else 0} 分)",
        f"- **剪辑与口播节奏指纹**：总长 `{video.duration_sec}s` ｜ 前 3 秒切镜 `{video.cuts_first_3s}` 次 ｜ 平均镜头 `{video.avg_shot_len_sec}s` ｜ 口播语速 `{analysis.speech_wpm if (analysis and analysis.speech_wpm) else '-'} WPM` ｜ 开场峰值 `{video.opening_audio_peak_db or '-'} dB`",
        f"- **锁定标的实体**：{entity.canonical_name if entity else '未关联'} ({entity.official_site_url or entity.primary_store_url if entity else '-'})",
        f"- **前 3 秒黄金钩子**：{analysis.hook_first_3s_desc if analysis else '-'}",
        f"- **可复用爆款公式**：{analysis.viral_formula if analysis else '-'}",
        "",
        "## 一、分镜与配音复刻指导",
    ]
    for s in segments:
        md_lines.append(
            f"- **`{s.start_sec:04.1f}s - {s.end_sec:04.1f}s` [{s.segment_role}]**：{s.visual_description}"
            + (f"（实测口播/花字：{s.dialogue_or_caption}）" if s.dialogue_or_caption else "")
        )

    if analysis and analysis.transcript_full_text:
        md_lines.extend(
            [
                "",
                "## 二、SenseVoice / 原生字幕实测口播全文",
                "",
                f"> {analysis.transcript_full_text}",
            ]
        )

    rgba_files = [m["transparent_rgba_file"] for m in copied_manifest if m.get("transparent_rgba_file")]
    if rgba_files or copied_manifest:
        md_lines.extend(
            [
                "",
                "## 三、下游 AI 视频二创（如心影 `爆款视频复刻`）直接喂入素材清单",
                "",
                f"- **纯净产品主体透明底 PNG（共 {len(rgba_files)} 张）**：" + (", ".join(f"`{f}`" for f in rgba_files) if rgba_files else "见 `master_assets/` 标准母版图"),
                "- **复刻指令模板**：保持原片前 3 秒切镜密度与口播语速，使用 `master_assets/` 下已剥离促销字样的纯净三视图作为图生视频首帧商品锚点，确保商品几何外观与 Logo 100% 真实一致。",
            ]
        )

    (kit_dir / "shooting_brief.md").write_text("\n".join(md_lines), encoding="utf-8")
    return kit_dir
