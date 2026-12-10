from __future__ import annotations

import base64
import json
import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import httpx
from sqlalchemy.orm import Session

from videosearch.connectors.sources import BilibiliPublicConnector, YtDlpUniversalConnector
from videosearch.core.config import settings
from videosearch.core.database import utc_now
from videosearch.entities.video import Video, VideoAnalysis, VideoMetricSnapshot, VideoSegment
from videosearch.media.asr import AsrResult, align_asr_to_segment_window
from videosearch.media.audio_pacing import estimate_speech_wpm
from videosearch.media.ocr_scanner import VideoOcrSummary
from videosearch.media.qr_scanner import QrScanSummary
from videosearch.repositories.entity_repo import creator_repo, promoted_entity_repo, video_asset_repo
from videosearch.repositories.fts_repo import rebuild_fts_row
from videosearch.repositories.job_repo import job_repo
from videosearch.repositories.video_repo import (
    video_analysis_repo,
    video_repo,
    video_segment_repo,
    video_snapshot_repo,
    viral_eval_repo,
)
from videosearch.schemas.domain import CreativeAnalysisPayload, RawVideoCandidate, SegmentBreakdownItem
from videosearch.scoring.classifier import classify_candidate, extract_search_passcodes, scan_compliance_flags
from videosearch.scoring.viral_engine import compute_weighted_engagement, score_candidate

TIER_RANK = {"S": 4, "A": 3, "B": 2, "C": 1}

CATEGORY_LABELS: dict[str, str] = {
    "ecommerce_product": "实物电商与奇特好物",
    "finance_microloan": "金融微贷与信贷防坑",
    "short_drama": "短剧投流与高光切片",
    "playable_game": "交互试玩与买量手游",
    "ai_knowledge_tool": "AI 工具与知识口播",
    "general_viral": "泛娱乐与通用爆款",
}

DOMAIN_SYNONYM_MAP: dict[str, list[str]] = {
    "充电宝": ["自带线移动电源 实测", "磁吸快充充电宝 开箱"],
    "吹风机": ["高速吹风机 测评", "负离子电吹风 实测"],
    "键盘": ["矮轴机械键盘 打字音", "客制化铝坨坨键盘 开箱"],
    "微贷": ["消费贷 真实利率 防坑", "正规借钱平台 额度测评"],
    "网贷": ["持牌消费金融 年化利率", "信贷周转 避坑科普"],
    "cash advance": ["instant cash app payday", "borrow money app review"],
    "短剧": ["豪门逆袭爽剧 高能片段", "热播短剧 一口气看完"],
    "reelshort": ["billionaire husband drama episode", "ceo revenge short drama"],
}

CATEGORY_EXPANSION_TEMPLATES: dict[str, list[str]] = {
    "finance_microloan": ["{q} 真实年化利率 测评", "{q} 避坑 防套路"],
    "short_drama": ["{q} 高燃反转 名场面", "{q} 全集解说 高能"],
    "ecommerce_product": ["{q} 深度实测 开箱", "{q} 值不值得买 对比"],
}


@dataclass
class AdaptiveHuntResult:
    queries_tried: list[str] = field(default_factory=list)
    candidates: list[RawVideoCandidate] = field(default_factory=list)
    qualifying_count: int = 0


def sync_video_fts(db: Session, video_id: int) -> None:
    video = video_repo.get_by_id(db, video_id)
    if not video:
        return
    analysis = video_analysis_repo.get_by_video_id(db, video_id)
    entity = promoted_entity_repo.get_by_id(db, video.promoted_entity_id) if video.promoted_entity_id else None
    rebuild_fts_row(
        db,
        video_id=video_id,
        title=video.title or "",
        description=video.description or "",
        entity_name=entity.canonical_name if entity else "",
        transcript_text=analysis.transcript_full_text if (analysis and analysis.transcript_full_text) else "",
        viral_formula=analysis.viral_formula if (analysis and analysis.viral_formula) else "",
    )


def expand_hunt_queries(seed_query: str, category: Optional[str] = None, max_rounds: int = 3) -> list[str]:
    q = seed_query.strip()
    if not q:
        return []
    out: list[str] = [q]
    if max_rounds <= 1:
        return out

    if settings.vlm_api_key:
        try:
            from openai import OpenAI

            client = OpenAI(api_key=settings.vlm_api_key, base_url=settings.vlm_base_url)
            resp = client.chat.completions.create(
                model=settings.vlm_model,
                messages=[
                    {
                        "role": "user",
                        "content": (
                            f"为短视频爆款检索词「{q}」（赛道：{category or '通用'}）生成2个同品类高热近义搜索词，"
                            "每行一个词，不要编号或解释。"
                        ),
                    }
                ],
                temperature=0.3,
            )
            lines = [ln.strip(" -•1234567890.") for ln in (resp.choices[0].message.content or "").splitlines()]
            for ln in lines:
                if ln and ln not in out:
                    out.append(ln)
                if len(out) >= max_rounds:
                    return out[:max_rounds]
        except Exception:
            pass

    low = q.lower()
    for kw, syns in DOMAIN_SYNONYM_MAP.items():
        if kw in low:
            for s in syns:
                if s not in out:
                    out.append(s)
                if len(out) >= max_rounds:
                    return out[:max_rounds]

    is_english = bool(re.fullmatch(r"[\x00-\x7F]+", q))
    templates = (
        ["{q} review unboxing", "{q} viral test"]
        if is_english
        else CATEGORY_EXPANSION_TEMPLATES.get(category or "", ["{q} 实测 开箱", "{q} 爆款 测评"])
    )
    for tpl in templates:
        cand_q = tpl.format(q=q).strip()
        if cand_q not in out:
            out.append(cand_q)
        if len(out) >= max_rounds:
            break
    return out[:max_rounds]


def discover_with_adaptive_replenish(
    seed_query: str,
    discover_fn: Callable[[str], list[RawVideoCandidate]],
    category: Optional[str] = None,
    min_tier: str = "B",
    max_harvest: int = 3,
    max_rounds: int = 3,
) -> AdaptiveHuntResult:
    min_rank = TIER_RANK.get(min_tier.upper(), 2)
    queries = expand_hunt_queries(seed_query, category=category, max_rounds=max_rounds)
    res = AdaptiveHuntResult()
    seen_keys: set[str] = set()

    for q in queries:
        res.queries_tried.append(q)
        batch = discover_fn(q) or []
        for cand in batch:
            if cand.dedup_key in seen_keys:
                continue
            seen_keys.add(cand.dedup_key)
            res.candidates.append(cand)
            _, v_cat, _ = classify_candidate(cand)
            v_score = score_candidate(cand, vertical_category=v_cat)
            if TIER_RANK.get(v_score.viral_tier, 1) >= min_rank:
                res.qualifying_count += 1
        if res.qualifying_count >= max_harvest:
            break
    return res


def build_baseline_analysis_payload(
    video: Video,
    asr_result: Optional[AsrResult] = None,
    qr_summary: Optional[QrScanSummary] = None,
    ocr_summary: Optional[VideoOcrSummary] = None,
) -> CreativeAnalysisPayload:
    dur = video.duration_sec or 15.0
    hook_end = min(3.0, round(dur * 0.25, 1))
    sell_end = max(hook_end + 1.0, round(dur * 0.78, 1))
    asr_txt = asr_result.full_text if (asr_result and asr_result.full_text) else ""
    ocr_txt = ocr_summary.highlights_text if (ocr_summary and ocr_summary.highlights_text) else ""
    text_blob = f"{video.title} {video.description or ''} {asr_txt} {ocr_txt}"

    cat = video.vertical_category
    if cat == "finance_microloan":
        fmt, vp, proof, motiv, hook_type = (
            "信贷痛点场景 + 测额/利率展示",
            "资金周转便捷性与费率清晰度",
            "界面测额流程展示与合规资质说明",
            "解决短期应急资金周转焦虑、降低填表摩擦",
            "资金周转痛点/账单场景切入",
        )
    elif cat == "short_drama":
        fmt, vp, proof, motiv, hook_type = (
            "高戏剧冲突短剧实拍切片",
            "强情绪反转与即时爽感",
            "高张力原片冲突表演直出",
            "悬念好奇心驱动点击跳转看全集",
            "前3秒身份反差/高潮冲突切入",
        )
    elif cat == "ecommerce_product":
        fmt, vp, proof, motiv, hook_type = (
            "实物近景实操演示 + 多角度展示",
            "实用功能升级与痛点解决",
            "特写镜头实测对比演示",
            "提升日常效率与即买即用体验",
            "日常使用痛点对比开场",
        )
    else:
        fmt, vp, proof, motiv, hook_type = (
            "短视频节奏叙事",
            "核心利益点直给",
            "画面实拍展示",
            "获取高密度信息或情绪共鸣",
            "视觉与话题悬念钩子",
        )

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
        ocr_highlights_text=ocr_txt or None,
        transcript_full_text=asr_txt or video.description,
        speech_wpm_override=asr_result.speech_wpm if asr_result else None,
        segments=segments,
    )


def try_call_external_vlm(
    video: Video,
    contact_sheet_path: Optional[Path],
    asr_result: Optional[AsrResult] = None,
    ocr_summary: Optional[VideoOcrSummary] = None,
) -> Optional[CreativeAnalysisPayload]:
    if not settings.vlm_api_key or not contact_sheet_path or not contact_sheet_path.is_file():
        return None
    try:
        from openai import OpenAI

        b64 = base64.b64encode(contact_sheet_path.read_bytes()).decode("ascii")
        client = OpenAI(api_key=settings.vlm_api_key, base_url=settings.vlm_base_url)
        asr_hint = f"\nASR实测口播全文：{asr_result.full_text[:1000]}" if (asr_result and asr_result.full_text) else ""
        ocr_hint = (
            f"\n画面OCR提取文字：{ocr_summary.highlights_text[:600]}"
            if (ocr_summary and ocr_summary.highlights_text)
            else ""
        )
        prompt = (
            "你是资深短视频爆款与买量素材拆解专家。请结合带秒数编号的关键帧拼图、口播与画面OCR文字，"
            "严格按 JSON 输出 CreativeAnalysisPayload 字段：generated_title, vertical_category, sub_category, "
            "ai_disclosure (无明确AI字样填'视频中未标明'), summary_overview, hook_type, hook_first_3s_desc, "
            "creative_format, value_proposition, proof_mechanism, audience_motivation, viral_formula, "
            "compliance_flags, extracted_search_passcodes, ocr_highlights_text, segments, "
            "entity_kind_hint, entity_name_clue, brand_or_developer_clue, model_or_sku_clue。\n"
            f"标题：{video.title}\n简介：{video.description or '无'}\n时长：{video.duration_sec or 0}s{asr_hint}{ocr_hint}"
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
    db: Session,
    video: Video,
    payload: CreativeAnalysisPayload,
    model_name: str = "host-agent-vlm",
) -> VideoAnalysis:
    if payload.generated_title and (not video.title or len(video.title.strip()) < 3):
        video.title = payload.generated_title
        video.is_title_generated = True
    if payload.vertical_category:
        video.vertical_category = payload.vertical_category
    if payload.sub_category:
        video.sub_category = payload.sub_category
    if payload.ai_disclosure:
        video.ai_disclosure = payload.ai_disclosure

    det_flags = scan_compliance_flags(
        f"{video.title} {video.description or ''} {payload.transcript_full_text or ''} {payload.ocr_highlights_text or ''}",
        video.vertical_category,
    )
    all_flags = list(dict.fromkeys([*payload.compliance_flags, *det_flags]))
    wpm = payload.speech_wpm_override or estimate_speech_wpm(
        payload.transcript_full_text or video.description, video.duration_sec
    )

    assert video.id is not None
    existing = video_analysis_repo.get_by_video_id(db, video.id)
    if not existing:
        existing = VideoAnalysis(video_id=video.id, summary_overview=payload.summary_overview)
        video_analysis_repo.add(db, existing)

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

    video_segment_repo.clear_by_video_id(db, video.id)
    frame_assets = video_asset_repo.list_by_video_id(db, video.id, asset_types=["video_keyframe"])
    for seg in payload.segments:
        nearest_asset_id: Optional[int] = None
        if frame_assets:
            mid_t = (seg.start_sec + seg.end_sec) * 0.5
            nearest = min(frame_assets, key=lambda a: abs((a.timestamp_sec or 0.0) - mid_t))
            nearest_asset_id = nearest.id
        video_segment_repo.add(
            db,
            VideoSegment(
                video_id=video.id,
                seq_order=seg.seq_order,
                start_sec=seg.start_sec,
                end_sec=seg.end_sec,
                segment_role=seg.segment_role,
                visual_description=seg.visual_description,
                dialogue_or_caption=seg.dialogue_or_caption,
                primary_asset_id=nearest_asset_id,
            ),
        )

    db.commit()
    sync_video_fts(db, video.id)
    db.commit()
    return existing


def synthesize_viral_insights(
    db: Session,
    category: Optional[str] = None,
    job_id: Optional[str] = None,
    min_tier: str = "C",
) -> dict[str, Any]:
    min_rank = TIER_RANK.get(min_tier.upper(), 1)
    all_videos = video_repo.list_filtered(db, category=category, job_id=job_id)
    eval_map = viral_eval_repo.map_by_video_id(db)
    ana_map = video_analysis_repo.map_by_video_id(db)
    ent_map = promoted_entity_repo.map_by_id(db)

    videos: list[Video] = []
    for v in all_videos:
        if v.id is None:
            continue
        ev = eval_map.get(v.id)
        t = ev.viral_tier if ev else "C"
        if TIER_RANK.get(t, 1) >= min_rank:
            videos.append(v)

    tier_counts = {"S": 0, "A": 0, "B": 0, "C": 0}
    cat_counts: Counter[str] = Counter()
    traffic_counts: Counter[str] = Counter()
    hook_type_counts: Counter[str] = Counter()
    compliance_counts: Counter[str] = Counter()

    durations: list[float] = []
    cuts_3s_list: list[int] = []
    asl_list: list[float] = []
    wpm_list: list[int] = []
    peak_db_list: list[float] = []
    top_hooks: list[dict[str, Any]] = []
    entity_clusters: dict[int, dict[str, Any]] = {}

    videos.sort(key=lambda x: (eval_map[x.id].viral_score if (x.id and x.id in eval_map) else 0.0), reverse=True)

    for v in videos:
        assert v.id is not None
        ev = eval_map.get(v.id)
        ana = ana_map.get(v.id)
        tier = ev.viral_tier if ev else "C"
        score = ev.viral_score if ev else 0.0
        tier_counts[tier] = tier_counts.get(tier, 0) + 1
        cat_counts[v.vertical_category] += 1
        traffic_counts[v.traffic_type] += 1

        if v.duration_sec and v.duration_sec > 0:
            durations.append(float(v.duration_sec))
        if v.cuts_first_3s is not None:
            cuts_3s_list.append(int(v.cuts_first_3s))
        if v.avg_shot_len_sec and v.avg_shot_len_sec > 0:
            asl_list.append(float(v.avg_shot_len_sec))
        if v.opening_audio_peak_db is not None:
            peak_db_list.append(float(v.opening_audio_peak_db))

        if ana:
            if ana.speech_wpm and ana.speech_wpm > 0:
                wpm_list.append(int(ana.speech_wpm))
            if ana.hook_type:
                hook_type_counts[ana.hook_type] += 1
            for fl in json.loads(ana.compliance_flags_json or "[]"):
                compliance_counts[str(fl)] += 1
            if len(top_hooks) < 6:
                top_hooks.append(
                    {
                        "video_id": v.id,
                        "title": v.title,
                        "platform": v.platform,
                        "category": v.vertical_category,
                        "tier": tier,
                        "score": score,
                        "hook_type": ana.hook_type,
                        "hook_first_3s_desc": ana.hook_first_3s_desc,
                        "viral_formula": ana.viral_formula,
                        "speech_wpm": ana.speech_wpm,
                        "cuts_first_3s": v.cuts_first_3s,
                    }
                )

        if v.promoted_entity_id and v.promoted_entity_id in ent_map:
            ent = ent_map[v.promoted_entity_id]
            assert ent.id is not None
            if ent.id not in entity_clusters:
                ent_assets = video_asset_repo.list_by_entity_id(db, ent.id)
                approved_assets = [a for a in ent_assets if (a.audit_status or "approved") == "approved"]
                entity_clusters[ent.id] = {
                    "entity_id": ent.id,
                    "name": ent.canonical_name,
                    "kind": ent.entity_kind,
                    "brand": ent.brand_or_developer,
                    "url": ent.official_site_url or ent.primary_store_url,
                    "approved_assets": len(approved_assets),
                    "video_count": 0,
                    "max_score": 0.0,
                    "hook_variants": [],
                }
            cl = entity_clusters[ent.id]
            cl["video_count"] += 1
            cl["max_score"] = max(cl["max_score"], score)
            cl["hook_variants"].append(
                {
                    "video_id": v.id,
                    "tier": tier,
                    "score": score,
                    "title": v.title,
                    "hook_desc": ana.hook_first_3s_desc if ana else None,
                }
            )

    pacing_benchmarks = {
        "median_duration_sec": round(statistics.median(durations), 1) if durations else None,
        "avg_cuts_first_3s": round(statistics.mean(cuts_3s_list), 2) if cuts_3s_list else None,
        "median_asl_sec": round(statistics.median(asl_list), 2) if asl_list else None,
        "median_speech_wpm": int(round(statistics.median(wpm_list))) if wpm_list else None,
        "avg_opening_peak_db": round(statistics.mean(peak_db_list), 1) if peak_db_list else None,
    }
    sorted_clusters = sorted(
        entity_clusters.values(), key=lambda c: (c["video_count"], c["max_score"]), reverse=True
    )
    scope_label = CATEGORY_LABELS.get(category or "", category or "全库跨赛道汇总") or "全库跨赛道汇总"
    if job_id:
        scope_label = f"采集批次 #{job_id} ({scope_label})"

    markdown_report = _render_synthesis_markdown(
        scope_label=scope_label,
        total_videos=len(videos),
        tier_counts=tier_counts,
        traffic_counts=dict(traffic_counts),
        pacing=pacing_benchmarks,
        hook_type_counts=hook_type_counts.most_common(6),
        top_hooks=top_hooks,
        clusters=sorted_clusters,
        compliance_counts=compliance_counts.most_common(6),
    )

    if job_id:
        job = job_repo.get_by_id(db, job_id)
        if job:
            job.synthesis_report_md = markdown_report
            db.commit()

    slug = category or (f"job_{job_id}" if job_id else "all_categories")
    report_path = settings.exports_dir / f"viral_insights_{slug}.md"
    report_path.write_text(markdown_report, encoding="utf-8")

    return {
        "scope": scope_label,
        "category": category,
        "job_id": job_id,
        "total_videos": len(videos),
        "tier_counts": tier_counts,
        "category_counts": dict(cat_counts),
        "traffic_counts": dict(traffic_counts),
        "pacing_benchmarks": pacing_benchmarks,
        "top_hook_types": [{"hook_type": k, "count": c} for k, c in hook_type_counts.most_common(8)],
        "top_hooks": top_hooks,
        "entity_clusters": sorted_clusters,
        "compliance_summary": [{"flag": k, "count": c} for k, c in compliance_counts.most_common(8)],
        "report_markdown": markdown_report,
        "saved_report_path": str(report_path),
    }


def _render_synthesis_markdown(
    scope_label: str,
    total_videos: int,
    tier_counts: dict[str, int],
    traffic_counts: dict[str, int],
    pacing: dict[str, Any],
    hook_type_counts: list[tuple[str, int]],
    top_hooks: list[dict[str, Any]],
    clusters: list[dict[str, Any]],
    compliance_counts: list[tuple[str, int]],
) -> str:
    sa_count = tier_counts.get("S", 0) + tier_counts.get("A", 0)
    lines = [
        f"# 赛道爆款钩子规律与二创复刻简报 — {scope_label}",
        "",
        f"- **统计样本量**：共 `{total_videos}` 条爆款样本（**S 级 `{tier_counts.get('S', 0)}` 条**、**A 级 `{tier_counts.get('A', 0)}` 条**、**B 级 `{tier_counts.get('B', 0)}` 条**，S+A 高价值占比 `{(sa_count / max(1, total_videos)) * 100:.0f}%`）",
        f"- **流量结构**：自然社媒爆款 `{traffic_counts.get('organic_viral', 0)}` 条 ｜ 商业买量投流 `{traffic_counts.get('paid_ad', 0)}` 条",
        "",
        "## 一、量化剪辑与口播节奏基线（Pacing DNA）",
        "",
        "| 指标维度 | 实测基线值 | 二创/拍摄执行建议 |",
        "| --- | --- | --- |",
        f"| 中位视频总时长 | `{pacing['median_duration_sec'] or '-'} 秒` | 控制单条完播节奏，避免前戏拖沓 |",
        f"| 前 3 秒平均切镜频次 | `{pacing['avg_cuts_first_3s'] if pacing['avg_cuts_first_3s'] is not None else '-'} 次` | 前 3 秒至少安排 1~2 次近景特写或反差画面切换 |",
        f"| 全片中位镜头时长 (ASL) | `{pacing['median_asl_sec'] or '-'} 秒/镜` | 核心卖点演示段保持快节奏视觉信息密度 |",
        f"| 口播中位语速 (WPM) | `{pacing['median_speech_wpm'] or '-'} 字(词)/分钟` | 按实测高完播语速配音，剔除气口停顿 |",
        f"| 开场 2 秒音量峰值 | `{pacing['avg_opening_peak_db'] if pacing['avg_opening_peak_db'] is not None else '-'} dB` | 第 0.2s 建议叠加强音效钩子（打字音/提示音/冲突台词） |",
        "",
        "## 二、高频前 3 秒钩子母题与 S/A 级脚本公式",
        "",
    ]
    if hook_type_counts:
        lines.append("**高频钩子分布**：" + " ｜ ".join(f"`{k}` ({c}条)" for k, c in hook_type_counts))
        lines.append("")
    for idx, hk in enumerate(top_hooks, start=1):
        wpm_note = f" · 语速 `{hk['speech_wpm']} WPM`" if hk.get("speech_wpm") else ""
        lines.append(
            f"{idx}. **[{hk['tier']}级 · {hk['score']:.1f}分] {hk['title']}** (`{hk['platform']}`{wpm_note})\n"
            f"   - **前3秒钩子**：{hk.get('hook_first_3s_desc') or '-'}\n"
            f"   - **复用公式**：{hk.get('viral_formula') or '-'}"
        )
    lines.extend(["", "## 三、锁定真实商品 / App / 短剧家族资产榜（1:N 标的聚合 · 100% 无损母版原图）", ""])
    if clusters:
        lines.append("| 排名 | 真实标的实体 | 类型 | 关联爆款数 | 最高爆款分 | 母版原图资产 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for r_idx, cl in enumerate(clusters[:10], start=1):
            lines.append(
                f"| {r_idx} | **{cl['name']}** ({cl['brand'] or '-'}) | `{cl['kind']}` | `{cl['video_count']}` 条 | `{cl['max_score']:.1f}` | `{cl['approved_assets']}` 张官方原图 |"
            )
    else:
        lines.append("- 当前筛选范围内暂无已溯源关联实体。")

    if compliance_counts:
        lines.extend(["", "## 四、赛道广告合规与风控预警汇总", ""])
        for fl, cnt in compliance_counts:
            lines.append(f"- ⚠️ **{fl}**（命中 `{cnt}` 条样本）")
    return "\n".join(lines) + "\n"


def refresh_watch_72h_queue(db: Session, video_ids: Optional[list[int]] = None) -> list[dict[str, Any]]:
    videos = (
        video_repo.list_filtered(db, video_ids=video_ids)
        if video_ids
        else video_repo.list_watch_72h_candidates(db)
    )
    results: list[dict[str, Any]] = []
    for v in videos:
        if v.id is None:
            continue
        fresh_cand = _refetch_live_candidate(v)
        prev_snaps = video_snapshot_repo.list_by_video_id(db, v.id)
        old_views = v.latest_views or 0
        old_ew = compute_weighted_engagement(
            v.latest_likes, v.latest_comments, v.latest_favorites, v.latest_shares
        )
        refreshed_live = False
        if fresh_cand:
            refreshed_live = True
            if fresh_cand.views is not None:
                v.latest_views = fresh_cand.views
            if fresh_cand.likes is not None:
                v.latest_likes = fresh_cand.likes
            if fresh_cand.favorites is not None:
                v.latest_favorites = fresh_cand.favorites
            if fresh_cand.comments is not None:
                v.latest_comments = fresh_cand.comments
            if fresh_cand.shares is not None:
                v.latest_shares = fresh_cand.shares
            new_snap = VideoMetricSnapshot(
                video_id=v.id,
                views=v.latest_views,
                likes=v.latest_likes,
                favorites=v.latest_favorites,
                comments=v.latest_comments,
                shares=v.latest_shares,
                active_ad_days=v.active_ad_days,
                ad_variant_count=v.ad_variant_count,
            )
            video_snapshot_repo.add(db, new_snap)
            db.flush()
            prev_snaps.append(new_snap)

            creator = creator_repo.get_by_id(db, v.creator_id) if v.creator_id else None
            fresh_cand.follower_count = fresh_cand.follower_count or (creator.follower_count if creator else None)
            fresh_cand.traffic_type = v.traffic_type
            v_score = score_candidate(fresh_cand, vertical_category=v.vertical_category)
            ev = viral_eval_repo.get_by_video_id(db, v.id)
            if ev:
                ev.viral_tier = v_score.viral_tier
                ev.viral_score = v_score.viral_score
                ev.daily_velocity_score = v_score.daily_velocity_score
                ev.evaluated_at = utc_now()

        new_views = v.latest_views or 0
        new_ew = compute_weighted_engagement(
            v.latest_likes, v.latest_comments, v.latest_favorites, v.latest_shares
        )
        ew_per_hour = 0.0
        views_per_hour = 0.0
        if len(prev_snaps) >= 2:
            s0, s1 = prev_snaps[0], prev_snaps[-1]
            dt_hours = max(0.05, (s1.captured_at - s0.captured_at).total_seconds() / 3600.0)
            ew0 = compute_weighted_engagement(s0.likes, s0.comments, s0.favorites, s0.shares)
            ew1 = compute_weighted_engagement(s1.likes, s1.comments, s1.favorites, s1.shares)
            ew_per_hour = round((ew1 - ew0) / dt_hours, 2)
            views_per_hour = round(((s1.views or 0) - (s0.views or 0)) / dt_hours, 2)

        ev_now = viral_eval_repo.get_by_video_id(db, v.id)
        results.append(
            {
                "video_id": v.id,
                "title": v.title,
                "platform": v.platform,
                "refreshed_live": refreshed_live,
                "snapshots_count": len(prev_snaps),
                "views_before": old_views,
                "views_now": new_views,
                "delta_views": new_views - old_views,
                "delta_weighted_engagement": round(new_ew - old_ew, 1),
                "views_per_hour_slope": views_per_hour,
                "ew_per_hour_slope": ew_per_hour,
                "viral_tier": ev_now.viral_tier if ev_now else "C",
                "viral_score": ev_now.viral_score if ev_now else 0.0,
            }
        )
    db.commit()
    results.sort(key=lambda r: (r["ew_per_hour_slope"], r["viral_score"]), reverse=True)
    return results


def _refetch_live_candidate(video: Video) -> Optional[RawVideoCandidate]:
    if video.platform == "bilibili" or "bilibili.com/video/BV" in (video.source_url or ""):
        m = re.search(r"(BV[0-9A-Za-z]{10})", f"{video.platform_video_id} {video.source_url}")
        if m:
            try:
                conn = BilibiliPublicConnector()
                with httpx.Client(
                    timeout=12.0,
                    follow_redirects=True,
                    headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/"},
                ) as client:
                    return conn._enrich_bvid_detail(client, m.group(1), {}, seed_category=video.vertical_category)
            except Exception:
                return None
    if (video.source_url or "").startswith(("http://", "https://")) and video.platform in ("youtube", "tiktok"):
        try:
            return YtDlpUniversalConnector().fetch_single_url(video.source_url, seed_category=video.vertical_category)
        except Exception:
            return None
    return None
