from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from videosearch.config import settings
from videosearch.db.models import Video, VideoAnalysis, VideoAsset, VideoSegment
from videosearch.db.session import sync_video_fts
from videosearch.media.asr import AsrResult, align_asr_to_segment_window
from videosearch.media.audio_pacing import estimate_speech_wpm
from videosearch.media.qr_scanner import QrScanSummary
from videosearch.schemas.domain import CreativeAnalysisPayload, SegmentBreakdownItem
from videosearch.scoring.classifier import extract_search_passcodes, scan_compliance_flags


def build_baseline_analysis_payload(
    video: Video,
    asr_result: Optional[AsrResult] = None,
    qr_summary: Optional[QrScanSummary] = None,
) -> CreativeAnalysisPayload:
    """Deterministic fallback breakdown enriched with real SenseVoice ASR & QR/Sun-Code clues."""
    dur = video.duration_sec or 15.0
    hook_end = min(3.0, round(dur * 0.25, 1))
    sell_end = max(hook_end + 1.0, round(dur * 0.78, 1))
    asr_txt = asr_result.full_text if asr_result and asr_result.full_text else ""
    text_blob = f"{video.title} {video.description or ''} {asr_txt}"

    cat = video.vertical_category
    if cat == "finance_microloan":
        fmt = "信贷痛点场景 + 测额/利率展示"
        vp = "资金周转便捷性与费率清晰度"
        proof = "界面测额流程展示与合规资质说明"
        motiv = "解决短期应急资金周转焦虑、降低填表摩擦"
        hook_type = "资金周转痛点/账单场景切入"
    elif cat == "short_drama":
        fmt = "高戏剧冲突短剧实拍切片"
        vp = "强情绪反转与即时爽感"
        proof = "高张力原片冲突表演直出"
        motiv = "悬念好奇心驱动点击跳转看全集"
        hook_type = "前3秒身份反差/高潮冲突切入"
    elif cat == "ecommerce_product":
        fmt = "实物近景实操演示 + 多角度展示"
        vp = "实用功能升级与痛点解决"
        proof = "特写镜头实测对比演示"
        motiv = "提升日常效率与即买即用体验"
        hook_type = "日常使用痛点对比开场"
    else:
        fmt = "短视频节奏叙事"
        vp = "核心利益点直给"
        proof = "画面实拍展示"
        motiv = "获取高密度信息或情绪共鸣"
        hook_type = "视觉与话题悬念钩子"

    flags = scan_compliance_flags(text_blob, cat)
    passcodes = extract_search_passcodes(text_blob)
    qr_urls: list[str] = []
    if qr_summary:
        qr_urls = list(qr_summary.qr_urls)
        for note in [*qr_summary.qr_raw_texts, *qr_summary.sun_code_notes]:
            if note and note not in passcodes:
                passcodes.append(note)

    hook_spoken = align_asr_to_segment_window(asr_result, 0.0, hook_end)
    sell_spoken = align_asr_to_segment_window(asr_result, hook_end, sell_end)
    cta_spoken = align_asr_to_segment_window(asr_result, sell_end, dur)

    segments = [
        SegmentBreakdownItem(
            seq_order=1,
            start_sec=0.0,
            end_sec=hook_end,
            segment_role="hook",
            visual_description=f"00:00-{hook_end:.1f}s 开场注意力钩子（前3秒切镜 {video.cuts_first_3s or 0} 次）",
            dialogue_or_caption=hook_spoken or video.title[:60],
        ),
        SegmentBreakdownItem(
            seq_order=2,
            start_sec=hook_end,
            end_sec=sell_end,
            segment_role="selling_point",
            visual_description=f"{hook_end:.1f}s-{sell_end:.1f}s 核心卖点/高潮展开（平均镜头时长 {video.avg_shot_len_sec or '-'}s）",
            dialogue_or_caption=sell_spoken or (video.description or "")[:90] or None,
        ),
        SegmentBreakdownItem(
            seq_order=3,
            start_sec=sell_end,
            end_sec=round(dur, 1),
            segment_role="cta",
            visual_description=f"{sell_end:.1f}s-{dur:.1f}s 结尾转化引导（落地页/主页橱窗/看全集引导）",
            dialogue_or_caption=cta_spoken,
        ),
    ]

    hook_desc = (
        f"前3秒实测口播钩子：「{asr_result.hook_first_3s_text[:54]}」"
        if (asr_result and asr_result.hook_first_3s_text)
        else f"开场 {hook_end:.1f}s 聚焦「{video.title[:36]}」建立停留锚点。"
    )

    return CreativeAnalysisPayload(
        vertical_category=cat,
        sub_category=video.sub_category,
        ai_disclosure=video.ai_disclosure or "视频中未标明",
        summary_overview=f"【{cat}】{video.title}（时长 {dur:.1f}s，平均镜头 {video.avg_shot_len_sec or '-'}s）。",
        hook_type=hook_type,
        hook_first_3s_desc=hook_desc,
        creative_format=fmt,
        value_proposition=vp,
        proof_mechanism=proof,
        audience_motivation=motiv,
        viral_formula=f"痛点/冲突钩子(0-{hook_end:.0f}s) → 核心利益实证({hook_end:.0f}-{sell_end:.0f}s) → 行动转化引导({sell_end:.0f}-{dur:.0f}s)",
        compliance_flags=flags,
        extracted_qr_urls=qr_urls,
        extracted_search_passcodes=passcodes,
        transcript_full_text=asr_txt or video.description,
        speech_wpm_override=asr_result.speech_wpm if asr_result else None,
        segments=segments,
    )


def try_call_external_vlm(
    video: Video,
    contact_sheet_path: Optional[Path],
    asr_result: Optional[AsrResult] = None,
) -> Optional[CreativeAnalysisPayload]:
    """Call OpenAI-compatible multimodal VLM if VIDEOSEARCH_VLM_API_KEY is configured."""
    if not settings.vlm_api_key or not contact_sheet_path or not contact_sheet_path.is_file():
        return None
    try:
        from openai import OpenAI

        b64 = base64.b64encode(contact_sheet_path.read_bytes()).decode("ascii")
        client = OpenAI(api_key=settings.vlm_api_key, base_url=settings.vlm_base_url)
        asr_hint = f"\nASR实测口播全文：{asr_result.full_text[:1000]}" if (asr_result and asr_result.full_text) else ""
        prompt = (
            "你是资深短视频爆款与买量素材拆解专家。请结合输入的带秒数编号关键帧拼图与视频标题简介，"
            "严格按 JSON 输出 CreativeAnalysisPayload 字段：generated_title, vertical_category "
            "(finance_microloan|short_drama|ecommerce_product|playable_game|ai_knowledge_tool|general_viral), "
            "sub_category, ai_disclosure (若画面无明确AI生成字样必须填'视频中未标明'), summary_overview, "
            "hook_type, hook_first_3s_desc, creative_format, value_proposition, proof_mechanism, "
            "audience_motivation, viral_formula, compliance_flags, extracted_search_passcodes, "
            "ocr_highlights_text, segments (含 seq_order, start_sec, end_sec, segment_role, visual_description, dialogue_or_caption), "
            "entity_kind_hint, entity_name_clue, brand_or_developer_clue, model_or_sku_clue。\n"
            f"视频标题：{video.title}\n简介：{video.description or '无'}\n精确时长：{video.duration_sec or 0} 秒{asr_hint}"
        )
        resp = client.chat.completions.create(
            model=settings.vlm_model,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                }
            ],
            temperature=0.2,
        )
        raw_json = resp.choices[0].message.content or "{}"
        return CreativeAnalysisPayload.model_validate_json(raw_json)
    except Exception:
        return None


def commit_analysis_to_db(
    session: Session,
    video: Video,
    payload: CreativeAnalysisPayload,
    model_name: str = "host-agent-vlm",
) -> VideoAnalysis:
    """Persist structured multimodal breakdown + timeline segments (links each segment to nearest keyframe asset)."""
    if payload.generated_title and (not video.title or len(video.title.strip()) < 3):
        video.title = payload.generated_title
        video.is_title_generated = True
    if payload.vertical_category:
        video.vertical_category = payload.vertical_category
    if payload.sub_category:
        video.sub_category = payload.sub_category
    if payload.ai_disclosure:
        video.ai_disclosure = payload.ai_disclosure

    # Merge deterministic compliance scan with VLM flags
    det_flags = scan_compliance_flags(
        f"{video.title} {video.description or ''} {payload.transcript_full_text or ''} {payload.ocr_highlights_text or ''}",
        video.vertical_category,
    )
    all_flags = list(dict.fromkeys([*payload.compliance_flags, *det_flags]))
    wpm = payload.speech_wpm_override or estimate_speech_wpm(
        payload.transcript_full_text or video.description, video.duration_sec
    )

    existing = session.exec(
        select(VideoAnalysis).where(VideoAnalysis.video_id == video.id)
    ).first()
    if not existing:
        existing = VideoAnalysis(video_id=video.id, summary_overview=payload.summary_overview)

    existing.summary_overview = payload.summary_overview
    existing.hook_type = payload.hook_type
    existing.hook_first_3s_desc = payload.hook_first_3s_desc
    existing.speech_wpm = wpm
    existing.creative_format = payload.creative_format
    existing.value_proposition = payload.value_proposition
    existing.proof_mechanism = payload.proof_mechanism
    existing.audience_motivation = payload.audience_motivation
    existing.viral_formula = payload.viral_formula
    existing.compliance_flags_json = json.dumps(all_flags, ensure_ascii=False)
    existing.extracted_qr_urls_json = json.dumps(payload.extracted_qr_urls, ensure_ascii=False)
    existing.extracted_search_passcodes_json = json.dumps(payload.extracted_search_passcodes, ensure_ascii=False)
    existing.ocr_highlights_text = payload.ocr_highlights_text
    existing.transcript_full_text = payload.transcript_full_text or video.description
    existing.model_name = model_name
    session.add(existing)
    session.add(video)

    # Replace old segments and bind each segment to nearest extracted video_keyframe asset
    old_segs = session.exec(select(VideoSegment).where(VideoSegment.video_id == video.id)).all()
    for osg in old_segs:
        session.delete(osg)

    frame_assets = session.exec(
        select(VideoAsset).where(
            VideoAsset.video_id == video.id,
            VideoAsset.asset_type == "video_keyframe",
        )
    ).all()

    for seg in payload.segments:
        nearest_asset_id: Optional[int] = None
        if frame_assets:
            mid_t = (seg.start_sec + seg.end_sec) * 0.5
            nearest = min(
                frame_assets,
                key=lambda a: abs((a.timestamp_sec or 0.0) - mid_t),
            )
            nearest_asset_id = nearest.id

        session.add(
            VideoSegment(
                video_id=video.id,
                seq_order=seg.seq_order,
                start_sec=seg.start_sec,
                end_sec=seg.end_sec,
                segment_role=seg.segment_role,
                visual_description=seg.visual_description,
                dialogue_or_caption=seg.dialogue_or_caption,
                primary_asset_id=nearest_asset_id,
            )
        )

    session.commit()
    sync_video_fts(session, video.id)
    session.commit()
    session.refresh(existing)
    return existing
