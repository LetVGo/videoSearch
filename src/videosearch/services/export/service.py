from __future__ import annotations

import io
import json
import re
import shutil
from pathlib import Path
from typing import Optional

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from PIL import Image as PILImage
from sqlalchemy.orm import Session

from videosearch.core.config import settings
from videosearch.entities.entity import PromotedEntity
from videosearch.entities.video import Video, VideoAsset
from videosearch.media.validator import normalize_data_rel_path
from videosearch.repositories.entity_repo import promoted_entity_repo, video_asset_repo
from videosearch.repositories.video_repo import (
    video_analysis_repo,
    video_repo,
    video_segment_repo,
    viral_eval_repo,
)

CATEGORY_SHEET_NAMES: dict[str, str] = {
    "finance_microloan": "金融微贷",
    "short_drama": "短剧投流与切片",
    "ecommerce_product": "实物电商好物",
    "playable_game": "交互式游戏",
    "ai_knowledge_tool": "AI与效率工具",
    "general_viral": "常规与泛娱乐爆款",
}

HEADERS = [
    "序号",
    "爆款等级(得分)",
    "流量属性",
    "广告/视频名",
    "时长",
    "AI 标记",
    "播放",
    "点赞",
    "收藏",
    "曝光 / 在投天数",
    "转化率",
    "剪辑与音频节奏指纹",
    "视频简介与逐秒结构时间点",
    "锁定真实商品 / App / 原剧档案",
    "同款官网 / 商店落地页链接",
    "原生母版视觉资产包(100%无损原图)",
    "来源 URL",
    "采集时间",
]


def _format_duration(sec: Optional[float]) -> str:
    if not sec or sec <= 0:
        return "-"
    mins = int(sec // 60)
    rem = int(round(sec % 60))
    return f"{mins:02d}:{rem:02d} ({sec:.1f}s)"


def _select_display_assets(db: Session, video: Video, entity: Optional[PromotedEntity]) -> list[VideoAsset]:
    assets: list[VideoAsset] = []
    if entity and entity.id:
        assets = [
            a
            for a in video_asset_repo.list_by_entity_id(db, entity.id)
            if (a.audit_status or "approved") == "approved"
        ]
    if not assets and video.id is not None:
        assets = video_asset_repo.list_by_video_id(db, video.id, asset_types=["video_keyframe"])
    return assets[:3]


def export_videos_to_excel(
    db: Session,
    output_path: Optional[Path] = None,
    category_filter: Optional[str] = None,
) -> Path:
    """Export categorized multi-sheet Excel workbook embedding unmodified master original thumbnails."""
    out_file = output_path or (settings.exports_dir / "videosearch_viral_report.xlsx")
    out_file.parent.mkdir(parents=True, exist_ok=True)

    videos = video_repo.list_filtered(db, category=category_filter)
    videos.sort(key=lambda v: v.collected_at, reverse=True)

    wb = Workbook()
    default_ws = wb.active

    grouped: dict[str, list[Video]] = {}
    for v in videos:
        grouped.setdefault(v.vertical_category or "general_viral", []).append(v)
    if not grouped:
        grouped["general_viral"] = []

    header_fill = PatternFill(start_color="443EF7", end_color="443EF7", fill_type="solid")
    header_font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Microsoft YaHei", size=9)
    link_font = Font(name="Microsoft YaHei", size=9, color="443EF7", underline="single")
    tier_s_fill = PatternFill(start_color="FFEAE6", end_color="FFEAE6", fill_type="solid")
    tier_a_fill = PatternFill(start_color="FFF4E5", end_color="FFF4E5", fill_type="solid")
    thin_border = Border(
        left=Side(style="thin", color="E2E4F0"),
        right=Side(style="thin", color="E2E4F0"),
        top=Side(style="thin", color="E2E4F0"),
        bottom=Side(style="thin", color="E2E4F0"),
    )
    col_widths = [6, 15, 13, 28, 13, 18, 12, 11, 11, 18, 10, 22, 46, 34, 26, 36, 24, 17]
    mem_buffers: list[io.BytesIO] = []

    for cat_code, cat_videos in grouped.items():
        sheet_title = CATEGORY_SHEET_NAMES.get(cat_code, cat_code)[:31]
        ws = wb.create_sheet(title=sheet_title)
        ws.freeze_panes = "A2"

        for col_idx, h_text in enumerate(HEADERS, start=1):
            cell = ws.cell(row=1, column=col_idx, value=h_text)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = thin_border
            ws.column_dimensions[get_column_letter(col_idx)].width = col_widths[col_idx - 1]
        ws.row_dimensions[1].height = 28

        enriched = []
        for v in cat_videos:
            ev = viral_eval_repo.get_by_video_id(db, v.id) if v.id is not None else None
            enriched.append((v, ev))
        enriched.sort(key=lambda pair: (pair[1].viral_score if pair[1] else 0.0), reverse=True)

        for row_num, (v, ev) in enumerate(enriched, start=2):
            assert v.id is not None
            idx_num = row_num - 1
            analysis = video_analysis_repo.get_by_video_id(db, v.id)
            segments = video_segment_repo.list_by_video_id(db, v.id)
            entity = promoted_entity_repo.get_by_id(db, v.promoted_entity_id) if v.promoted_entity_id else None

            tier_str = f"{ev.viral_tier}级 ({ev.viral_score:.1f})" if ev else "未评级"
            exposure_parts = []
            if v.impressions_range:
                exposure_parts.append(f"曝光:{v.impressions_range}")
            if v.active_ad_days:
                exposure_parts.append(f"在投:{v.active_ad_days}天")
            if v.platform_cvr_tier:
                exposure_parts.append(f"分位:{v.platform_cvr_tier}")
            exposure_str = " | ".join(exposure_parts)
            cvr_str = f"{v.disclosed_cvr:.2f}%" if v.disclosed_cvr is not None else ""

            pacing_lines = [
                f"前3秒切镜: {v.cuts_first_3s if v.cuts_first_3s is not None else '-'} 次",
                f"平均镜头(ASL): {v.avg_shot_len_sec if v.avg_shot_len_sec is not None else '-'}s",
            ]
            if v.opening_audio_peak_db is not None:
                pacing_lines.append(f"开场2s峰值: {v.opening_audio_peak_db:.1f} dB")
            if analysis and analysis.speech_wpm:
                pacing_lines.append(f"语速: {analysis.speech_wpm} 字/分")

            desc_lines = []
            if analysis:
                desc_lines.append(f"【概述】{analysis.summary_overview}")
                if analysis.viral_formula:
                    desc_lines.append(f"【爆款公式】{analysis.viral_formula}")
                for seg in segments:
                    desc_lines.append(
                        f"• {seg.start_sec:04.1f}s-{seg.end_sec:04.1f}s [{seg.segment_role}] {seg.visual_description}"
                    )
                flags = json.loads(analysis.compliance_flags_json or "[]")
                if flags:
                    desc_lines.append(f"【合规扫描】{'; '.join(flags)}")
            else:
                desc_lines.append(v.description or v.title)

            entity_text = "未锁定具体外部SKU"
            entity_link = v.landing_page_url or ""
            if entity:
                ev_chain = json.loads(entity.evidence_chain_json or "[]")
                entity_lines = [
                    f"【{entity.entity_kind}】{entity.canonical_name}",
                    f"主体/品牌: {entity.brand_or_developer or '-'} | 型号/ID: {entity.model_or_bundle_id or '-'}",
                    f"价格/评分: {entity.seller_price_display or '-'} | 置信度: {entity.grounding_confidence:.2f}",
                ]
                if ev_chain:
                    entity_lines.append(f"证据: {ev_chain[0][:48]}")
                entity_text = "\n".join(entity_lines)
                entity_link = entity.official_site_url or entity.primary_store_url or entity_link

            chosen_assets = _select_display_assets(db, v, entity)
            asset_caption = "\n".join(
                f"[{a.asset_slot}] {a.width_px or ''}x{a.height_px or ''} (原图)" for a in chosen_assets
            )

            row_values = [
                idx_num,
                tier_str,
                v.traffic_type,
                v.title,
                _format_duration(v.duration_sec),
                v.ai_disclosure,
                v.latest_views if v.latest_views is not None else "",
                v.latest_likes if v.latest_likes is not None else "",
                v.latest_favorites if v.latest_favorites is not None else "",
                exposure_str,
                cvr_str,
                "\n".join(pacing_lines),
                "\n".join(desc_lines),
                entity_text,
                entity_link,
                asset_caption,
                v.source_url,
                v.collected_at.strftime("%Y-%m-%d %H:%M"),
            ]
            ws.row_dimensions[row_num].height = 96
            for c_idx, val in enumerate(row_values, start=1):
                cell = ws.cell(row=row_num, column=c_idx, value=val)
                cell.font = body_font
                cell.border = thin_border
                cell.alignment = Alignment(
                    horizontal="center" if c_idx in (1, 2, 3, 5, 7, 8, 9, 11, 18) else "left",
                    vertical="top",
                    wrap_text=True,
                )

            if ev and ev.viral_tier == "S":
                ws.cell(row=row_num, column=2).fill = tier_s_fill
            elif ev and ev.viral_tier == "A":
                ws.cell(row=row_num, column=2).fill = tier_a_fill

            if entity_link and entity_link.startswith(("http://", "https://")):
                lcell = ws.cell(row=row_num, column=15)
                lcell.hyperlink = entity_link
                lcell.font = link_font
            if v.source_url.startswith(("http://", "https://")):
                scell = ws.cell(row=row_num, column=17)
                scell.hyperlink = v.source_url
                scell.font = link_font

            # Embed authentic master original image thumbnail (no cutout distortion)
            if chosen_assets:
                _, first_abs, _ = normalize_data_rel_path(chosen_assets[0].local_rel_path)
                if first_abs and first_abs.is_file():
                    try:
                        with PILImage.open(first_abs) as pim:
                            if pim.mode in ("RGBA", "LA"):
                                bg = PILImage.new("RGB", pim.size, (255, 255, 255))
                                rgba = pim.convert("RGBA")
                                bg.paste(rgba, mask=rgba.split()[3])
                                thumb = bg
                            else:
                                thumb = pim.convert("RGB")
                            thumb.thumbnail((110, 110), PILImage.Resampling.LANCZOS)
                            buf = io.BytesIO()
                            thumb.save(buf, format="PNG")
                            buf.seek(0)
                            mem_buffers.append(buf)
                            xl_img = XLImage(buf)
                            ws.add_image(xl_img, f"P{row_num}")
                    except Exception:
                        pass

    if default_ws in wb.worksheets and len(wb.worksheets) > 1:
        wb.remove(default_ws)
    wb.save(out_file)
    return out_file


def export_remake_kit(db: Session, video_id: int) -> Optional[Path]:
    """Package 100% unmodified authentic master original assets + storyboard JSON/MD for AI remake."""
    video = video_repo.get_by_id(db, video_id)
    if not video or video.id is None:
        return None
    analysis = video_analysis_repo.get_by_video_id(db, video.id)
    ev = viral_eval_repo.get_by_video_id(db, video.id)
    segments = video_segment_repo.list_by_video_id(db, video.id)
    entity = promoted_entity_repo.get_by_id(db, video.promoted_entity_id) if video.promoted_entity_id else None

    safe_name = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff_-]+", "_", video.title)[:36].strip("_")
    kit_dir = settings.exports_dir / "remake_kits" / f"vid_{video.id}_{safe_name}"
    assets_out = kit_dir / "master_assets"
    assets_out.mkdir(parents=True, exist_ok=True)

    assets: list[VideoAsset] = []
    if entity and entity.id:
        assets.extend(video_asset_repo.list_by_entity_id(db, entity.id))
    assets.extend(
        video_asset_repo.list_by_video_id(db, video.id, asset_types=["video_keyframe", "contact_sheet"])
    )

    copied_manifest = []
    for idx, a in enumerate(assets, start=1):
        if (a.audit_status or "approved") != "approved":
            continue
        _, src_abs, _ = normalize_data_rel_path(a.local_rel_path)
        if src_abs and src_abs.is_file():
            dst_name = f"{idx:02d}_{a.asset_slot}_{src_abs.name}"
            shutil.copy2(src_abs, assets_out / dst_name)
            copied_manifest.append(
                {
                    "file": f"master_assets/{dst_name}",
                    "asset_type": a.asset_type,
                    "slot": a.asset_slot,
                    "provenance": a.provenance,
                    "resolution": f"{a.width_px}x{a.height_px}" if a.width_px else None,
                    "note": a.audit_reason or a.angle_or_ui_note,
                }
            )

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
        "ocr_highlights_text": analysis.ocr_highlights_text if analysis else None,
        "extracted_qr_urls": json.loads(analysis.extracted_qr_urls_json or "[]") if analysis else [],
        "extracted_search_passcodes": json.loads(analysis.extracted_search_passcodes_json or "[]")
        if analysis
        else [],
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
        json.dumps(storyboard, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    md_lines = [
        f"# 爆款二创生产包 (Remake Kit)：{video.title}",
        "",
        f"- **爆款评级**：{ev.viral_tier if ev else '-'} 级 ({ev.viral_score if ev else 0} 分)",
        f"- **剪辑与口播节奏指纹**：总长 `{video.duration_sec}s` ｜ 前 3 秒切镜 `{video.cuts_first_3s}` 次 ｜ 平均镜头 `{video.avg_shot_len_sec}s` ｜ 口播语速 `{analysis.speech_wpm if (analysis and analysis.speech_wpm) else '-'} WPM`",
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
        md_lines.extend(["", "## 二、实测口播全文", "", f"> {analysis.transcript_full_text}"])

    (kit_dir / "shooting_brief.md").write_text("\n".join(md_lines), encoding="utf-8")
    return kit_dir
