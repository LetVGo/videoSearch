from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Optional

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from PIL import Image as PILImage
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
    "原生视觉资产包(原图三视图 / App图标截图 / 海报)",
    "来源 URL",
    "采集时间",
]


def _format_duration(sec: Optional[float]) -> str:
    if not sec or sec <= 0:
        return "-"
    mins = int(sec // 60)
    rem = int(round(sec % 60))
    return f"{mins:02d}:{rem:02d} ({sec:.1f}s)"


def export_videos_to_excel(
    session: Session,
    output_path: Optional[Path] = None,
    category_filter: Optional[str] = None,
) -> Path:
    """Export categorized multi-sheet Excel workbook with embedded original 3-view / App icon / keyframe thumbnails."""
    out_file = output_path or (settings.exports_dir / "videosearch_viral_report.xlsx")
    out_file.parent.mkdir(parents=True, exist_ok=True)

    stmt = select(Video).order_by(Video.collected_at.desc())
    if category_filter:
        stmt = stmt.where(Video.vertical_category == category_filter)
    videos = list(session.exec(stmt).all())

    wb = Workbook()
    # Remove default sheet once we add category sheets
    default_ws = wb.active

    grouped: dict[str, list[Video]] = {}
    for v in videos:
        grouped.setdefault(v.vertical_category or "general_viral", []).append(v)

    if not grouped:
        grouped["general_viral"] = []

    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Microsoft YaHei", size=9)
    link_font = Font(name="Microsoft YaHei", size=9, color="2563EB", underline="single")
    tier_s_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    tier_a_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    thin_border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    col_widths = [6, 15, 13, 28, 13, 18, 12, 11, 11, 18, 10, 22, 46, 34, 26, 36, 24, 17]

    # Keep track of in-memory PNG buffers so openpyxl saves cleanly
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

        # Sort inside sheet by viral score descending
        enriched = []
        for v in cat_videos:
            ev = session.exec(select(ViralEvaluation).where(ViralEvaluation.video_id == v.id)).first()
            enriched.append((v, ev))
        enriched.sort(key=lambda pair: (pair[1].viral_score if pair[1] else 0.0), reverse=True)

        for row_num, (v, ev) in enumerate(enriched, start=2):
            idx_num = row_num - 1
            analysis = session.exec(select(VideoAnalysis).where(VideoAnalysis.video_id == v.id)).first()
            segments = list(
                session.exec(
                    select(VideoSegment)
                    .where(VideoSegment.video_id == v.id)
                    .order_by(VideoSegment.seq_order)
                ).all()
            )
            entity = session.get(PromotedEntity, v.promoted_entity_id) if v.promoted_entity_id else None

            tier_str = f"{ev.viral_tier}级 ({ev.viral_score:.1f})" if ev else "未评级"
            exposure_parts = []
            if v.impressions_range:
                exposure_parts.append(f"曝光:{v.impressions_range}")
            if v.active_ad_days:
                exposure_parts.append(f"在投:{v.active_ad_days}天")
            if v.platform_cvr_tier:
                exposure_parts.append(f"分位:{v.platform_cvr_tier}")
            exposure_str = " | ".join(exposure_parts) if exposure_parts else ""

            cvr_str = f"{v.disclosed_cvr:.2f}%" if v.disclosed_cvr is not None else ""

            pacing_lines = [
                f"前3秒切镜: {v.cuts_first_3s if v.cuts_first_3s is not None else '-'} 次",
                f"平均镜头(ASL): {v.avg_shot_len_sec if v.avg_shot_len_sec is not None else '-'}s",
            ]
            if v.opening_audio_peak_db is not None:
                pacing_lines.append(f"开场2s峰值: {v.opening_audio_peak_db:.1f} dB")
            if analysis and analysis.speech_wpm:
                pacing_lines.append(f"语速: {analysis.speech_wpm} 字/分")
            if v.bgm_title:
                pacing_lines.append(f"BGM: {v.bgm_title[:24]}")

            # Build structured breakdown text with timestamps
            desc_lines = []
            if analysis:
                desc_lines.append(f"【概述】{analysis.summary_overview}")
                if analysis.viral_formula:
                    desc_lines.append(f"【爆款公式】{analysis.viral_formula}")
                for seg in segments:
                    desc_lines.append(
                        f"• {seg.start_sec:04.1f}s-{seg.end_sec:04.1f}s [{seg.segment_role}] {seg.visual_description}"
                    )
                desc_lines.append(
                    f"【四维】{analysis.creative_format or '-'} | {analysis.value_proposition or '-'} | {analysis.proof_mechanism or '-'}"
                )
                flags = json.loads(analysis.compliance_flags_json or "[]")
                if flags:
                    desc_lines.append(f"【合规扫描】{'; '.join(flags)}")
            else:
                desc_lines.append(v.description or v.title)

            # Grounded entity summary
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

            # Gather up to 3 visual assets (prefer entity master 3-views / App icon+screens, fallback to video keyframes)
            chosen_assets = _select_display_assets(session, v, entity)
            asset_caption = "\n".join(
                f"[{a.asset_slot}] {a.width_px or ''}x{a.height_px or ''}" for a in chosen_assets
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

            # Embed first best master image thumbnail directly in Column 16 (P)
            if chosen_assets:
                best_rel = chosen_assets[0].clean_cutout_rel_path or chosen_assets[0].local_rel_path
                first_asset_path = settings.resolved_data_dir / best_rel
                if first_asset_path.is_file():
                    try:
                        with PILImage.open(first_asset_path) as pim:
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


def _select_display_assets(
    session: Session,
    video: Video,
    entity: Optional[PromotedEntity],
) -> list[VideoAsset]:
    picked: list[VideoAsset] = []
    if entity and entity.id:
        ent_assets = [
            ea
            for ea in session.exec(select(VideoAsset).where(VideoAsset.entity_id == entity.id)).all()
            if getattr(ea, "audit_status", "approved") == "approved"
        ]
        # Order priority: front / icon_1024 / poster -> side / store_screen -> back_or_detail -> real_shot
        slot_order = {
            "front": 1,
            "icon_1024": 1,
            "poster": 1,
            "side": 2,
            "store_screen": 2,
            "back_or_detail": 3,
            "real_shot": 4,
        }
        ent_assets.sort(key=lambda a: slot_order.get(a.asset_slot, 9))
        picked.extend(ent_assets[:3])

    if len(picked) < 3:
        vid_frames = list(
            session.exec(
                select(VideoAsset).where(
                    VideoAsset.video_id == video.id,
                    VideoAsset.asset_type == "video_keyframe",
                )
            ).all()
        )
        vid_frames.sort(key=lambda a: (a.sharpness_score or 0.0), reverse=True)
        for vf in vid_frames:
            if len(picked) >= 3:
                break
            picked.append(vf)
    return picked
