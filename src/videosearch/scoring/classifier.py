from __future__ import annotations

import re
from typing import Optional

from videosearch.schemas.domain import RawVideoCandidate

CATEGORY_KEYWORDS: dict[str, tuple[str, list[str]]] = {
    "finance_microloan": (
        "消费信贷与微贷周转",
        [
            "微贷", "借钱", "贷款", "周转", "测额", "额度", "分期", "年化", "利率",
            "度小满", "有钱花", "360借条", "奇富借条", "放心借", "微粒贷", "借呗",
            "cash advance", "instant loan", "payday", "earnin", "brigit", "dave app",
            "credit line", "personal loan", "征信", "免押",
        ],
    ),
    "short_drama": (
        "短剧切片与剧场投流",
        [
            "短剧", "全集", "大结局", "逆袭", "豪门", "霸总", "闪婚", "退婚", "战神",
            "赘婿", "红果", "剧场", "reelshort", "dramabox", "shortmax", "goodshort",
            "billionaire", "alpha", "revenge drama", "ceo", "离婚", "总裁",
        ],
    ),
    "playable_game": (
        "交互试玩与手游买量",
        [
            "playable", "试玩", "小游戏", "互动广告", "pull the pin", "merge",
            "tower defense", "手游", "mraid",
        ],
    ),
    "ecommerce_product": (
        "实物电商与好物带货",
        [
            "好物", "开箱", "测评", "充电宝", "磁吸", "支架", "吹风机", "耳机",
            "家电", "美妆", "护肤", "数码", "unboxing", "review", "gadget",
            "must have", "tiktok made me buy", "同款",
        ],
    ),
    "ai_knowledge_tool": (
        "AI工具与效率知识",
        [
            "ai工具", "大模型", "效率神器", "saas", "agent", "一键生成", "自动剪辑",
        ],
    ),
}

FINANCE_RISKY_PATTERNS: list[tuple[str, str]] = [
    (r"百分百下款|100%下款|必下款|包过", "高危违规承诺：保底/必下款暗示"),
    (r"无视征信|黑户可借|不查征信", "高危违规承诺：征信豁免误导"),
    (r"零利息|0息免费借", "合规风险：免息宣传需核验真实综合年化成本"),
]

GENERAL_EXTREME_PATTERNS: list[tuple[str, str]] = [
    (r"全网第一|世界第一|国家级|顶级神仙", "广告法极限词提示"),
]


def classify_candidate(candidate: RawVideoCandidate) -> tuple[str, str, Optional[str]]:
    """Return (traffic_type, vertical_category, sub_category)."""
    traffic_type = candidate.traffic_type or "organic_viral"
    if candidate.active_ad_days and candidate.active_ad_days > 0:
        traffic_type = "paid_ad"
    elif candidate.landing_page_url and traffic_type == "organic_viral":
        traffic_type = "native_spark_ad"

    if candidate.seed_category and candidate.seed_category in CATEGORY_KEYWORDS:
        sub_default, _ = CATEGORY_KEYWORDS[candidate.seed_category]
        return traffic_type, candidate.seed_category, sub_default

    blob = f"{candidate.title} {candidate.description or ''} {candidate.subtitle_text or ''}".lower()
    best_cat = "general_viral"
    best_sub: Optional[str] = "泛娱乐与综合爆款"
    best_hits = 0

    for cat, (sub_label, keywords) in CATEGORY_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw.lower() in blob)
        if hits > best_hits:
            best_hits = hits
            best_cat = cat
            best_sub = sub_label

    return traffic_type, best_cat, best_sub


def scan_compliance_flags(text_blob: str, vertical_category: str) -> list[str]:
    """Deterministic compliance & ad-policy risk scanner (especially for Finance Microloan)."""
    flags: list[str] = []
    if not text_blob:
        return flags

    if vertical_category == "finance_microloan":
        for pat, msg in FINANCE_RISKY_PATTERNS:
            if re.search(pat, text_blob, re.IGNORECASE):
                flags.append(msg)
        if not re.search(r"年化|APR|利率|综合资金成本", text_blob, re.IGNORECASE):
            flags.append("微贷合规提示：文案/台词中未检出显式『年化利率/APR』文字披露，需核验画面底部小字")

    for pat, msg in GENERAL_EXTREME_PATTERNS:
        if re.search(pat, text_blob, re.IGNORECASE):
            flags.append(msg)

    return flags


def extract_search_passcodes(text_blob: str) -> list[str]:
    """Extract platform search passcodes or guided search tokens from caption/transcript."""
    if not text_blob:
        return []
    results: list[str] = []
    patterns = [
        r"搜(?:索)?(?:口令|同款|关键词)?[：:\s]*[【\[「\"']([^】\]」\"']{2,24})[】\]」\"']",
        r"口令[：:\s]*([A-Za-z0-9\u4e00-\u9fa5]{3,16})",
    ]
    for pat in patterns:
        for m in re.finditer(pat, text_blob):
            val = m.group(1).strip()
            if val and val not in results:
                results.append(val)
    return results
