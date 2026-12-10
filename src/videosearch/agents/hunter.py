from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Optional

from videosearch.config import settings
from videosearch.schemas.domain import RawVideoCandidate
from videosearch.scoring.classifier import classify_candidate
from videosearch.scoring.viral_engine import score_candidate

TIER_RANK = {"S": 4, "A": 3, "B": 2, "C": 1}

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


def expand_hunt_queries(
    seed_query: str,
    category: Optional[str] = None,
    max_rounds: int = 3,
) -> list[str]:
    """Generate up to `max_rounds` distinct search queries (deterministic synonym matrix + optional LLM)."""
    q = seed_query.strip()
    if not q:
        return []
    out: list[str] = [q]
    if max_rounds <= 1:
        return out

    # Optional external LLM query expansion if configured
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
    if is_english:
        templates = ["{q} review unboxing", "{q} viral test"]
    else:
        templates = CATEGORY_EXPANSION_TEMPLATES.get(
            category or "",
            ["{q} 实测 开箱", "{q} 爆款 测评"],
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
    """Run Stage 1 Discovery + Stage 2 in-memory Viral Gate pre-check, expanding queries up to `max_rounds`
    only when initial viral pass count `< max_harvest` (deduplicated by `dedup_key`).
    """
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
