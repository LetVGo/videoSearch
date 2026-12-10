from __future__ import annotations

import json
import statistics
from collections import Counter
from typing import Any, Optional

from sqlmodel import Session, select

from videosearch.config import settings
from videosearch.db.models import (
    CollectionJob,
    PromotedEntity,
    Video,
    VideoAnalysis,
    VideoAsset,
    ViralEvaluation,
)

CATEGORY_LABELS: dict[str, str] = {
    "ecommerce_product": "实物电商与奇特好物",
    "finance_microloan": "金融微贷与信贷防坑",
    "short_drama": "短剧投流与高光切片",
    "playable_game": "交互试玩与买量手游",
    "ai_knowledge_tool": "AI 工具与知识口播",
    "general_viral": "泛娱乐与通用爆款",
}

TIER_RANK = {"S": 4, "A": 3, "B": 2, "C": 1}


def synthesize_viral_insights(
    session: Session,
    category: Optional[str] = None,
    job_id: Optional[str] = None,
    min_tier: str = "C",
) -> dict[str, Any]:
    """Synthesizer Agent: Aggregate deterministic pacing DNA, hook formulas, 1:N entity clusters,
    and compliance warnings across stored viral videos, outputting both structured JSON & Markdown report.
    """
    min_rank = TIER_RANK.get(min_tier.upper(), 1)
    stmt = select(Video)
    if category:
        stmt = stmt.where(Video.vertical_category == category)
    if job_id:
        stmt = stmt.where(Video.last_job_id == job_id)

    all_videos = list(session.exec(stmt).all())
    eval_map = {e.video_id: e for e in session.exec(select(ViralEvaluation)).all()}
    ana_map = {a.video_id: a for a in session.exec(select(VideoAnalysis)).all()}
    ent_map = {e.id: e for e in session.exec(select(PromotedEntity)).all()}

    videos: list[Video] = []
    for v in all_videos:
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

    # Sort videos descending by viral_score
    videos.sort(key=lambda x: (eval_map.get(x.id).viral_score if eval_map.get(x.id) else 0.0), reverse=True)

    for v in videos:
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
            if ent.id not in entity_clusters:
                ent_assets = list(
                    session.exec(select(VideoAsset).where(VideoAsset.entity_id == ent.id)).all()
                )
                approved_assets = [a for a in ent_assets if getattr(a, "audit_status", "approved") == "approved"]
                pure_cutout_cnt = sum(1 for a in approved_assets if a.clean_cutout_rel_path)
                entity_clusters[ent.id] = {
                    "entity_id": ent.id,
                    "name": ent.canonical_name,
                    "kind": ent.entity_kind,
                    "brand": ent.brand_or_developer,
                    "url": ent.official_site_url or ent.primary_store_url,
                    "approved_assets": len(approved_assets),
                    "pure_cutouts": pure_cutout_cnt,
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
        entity_clusters.values(),
        key=lambda c: (c["video_count"], c["max_score"]),
        reverse=True,
    )

    scope_label = CATEGORY_LABELS.get(category or "", category) if category else "全库跨赛道汇总"
    if job_id:
        scope_label = f"采集批次 #{job_id} ({scope_label})"

    markdown_report = _render_synthesis_markdown(
        scope_label=scope_label,
        total_videos=len(videos),
        tier_counts=tier_counts,
        cat_counts=dict(cat_counts),
        traffic_counts=dict(traffic_counts),
        pacing=pacing_benchmarks,
        hook_type_counts=hook_type_counts.most_common(6),
        top_hooks=top_hooks,
        clusters=sorted_clusters,
        compliance_counts=compliance_counts.most_common(6),
    )

    if job_id:
        job = session.get(CollectionJob, job_id)
        if job:
            job.synthesis_report_md = markdown_report
            session.add(job)
            session.commit()

    # Persist latest markdown file in exports/ for direct sharing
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
    cat_counts: dict[str, int],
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
        f"- **统计样本量**：共 `{total_videos}` 条爆款样本（其中 **S 级 `{tier_counts.get('S', 0)}` 条**、**A 级 `{tier_counts.get('A', 0)}` 条**、**B 级 `{tier_counts.get('B', 0)}` 条**，S+A 高价值占比 `{(sa_count / max(1, total_videos)) * 100:.0f}%`）",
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

    lines.extend(["", "## 三、锁定真实商品 / App / 短剧家族资产榜（1:N 标的聚合）", ""])
    if clusters:
        lines.append("| 排名 | 真实标的实体 | 类型 | 关联爆款数 | 最高爆款分 | 母版/纯净三视图资产 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for r_idx, cl in enumerate(clusters[:10], start=1):
            cut_badge = (
                f"{cl['pure_cutouts']} 张纯净抠图 / {cl['approved_assets']} 张母版"
                if cl["pure_cutouts"]
                else f"{cl['approved_assets']} 张官方原图"
            )
            lines.append(
                f"| {r_idx} | **{cl['name']}** ({cl['brand'] or '-'}) | `{cl['kind']}` | `{cl['video_count']}` 条 | `{cl['max_score']:.1f}` | {cut_badge} |"
            )
    else:
        lines.append("- 当前筛选范围内暂无已溯源关联实体。")

    if compliance_counts:
        lines.extend(["", "## 四、赛道广告合规与风控预警汇总", ""])
        for fl, cnt in compliance_counts:
            lines.append(f"- ⚠️ **{fl}**（命中 `{cnt}` 条样本，二创改编时务必保留合规免责声明或弱化绝对化承诺）")

    return "\n".join(lines) + "\n"
