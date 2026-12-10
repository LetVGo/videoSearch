from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

MOBILE_UA_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
}

AGGREGATOR_DOMAINS = (
    "linktr.ee",
    "beacons.ai",
    "solo.to",
    "bio.site",
    "lnk.bio",
    "taplink.cc",
    "msha.ke",
)

SOCIAL_PLATFORM_DOMAINS = (
    "tiktok.com",
    "douyin.com",
    "youtube.com",
    "youtu.be",
    "bilibili.com",
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "xiaohongshu.com",
)


@dataclass
class HoppedLandingInfo:
    initial_url: str
    final_url: str
    page_title: str = ""
    detected_kind: str = "unknown"  # product_page | app_store | h5_lead_form | aggregator | unknown
    app_store_url: Optional[str] = None
    matched_outbound_urls: list[str] = field(default_factory=list)
    h5_form_fields: list[str] = field(default_factory=list)
    html_text: str = ""


def inspect_url_with_mobile_ua(
    url: str,
    keyword_hints: Optional[list[str]] = None,
) -> Optional[HoppedLandingInfo]:
    """Follow redirects using an authentic iOS Mobile UA (anti-cloaking), expand Linktree aggregators, and detect H5 lead forms."""
    if not url or not url.startswith(("http://", "https://")):
        return None

    keyword_hints = [k.lower() for k in (keyword_hints or []) if k]
    try:
        with httpx.Client(timeout=20.0, follow_redirects=True, headers=MOBILE_UA_HEADERS) as client:
            resp = client.get(url)
            final_url = str(resp.url)
            html = resp.text if "text/html" in resp.headers.get("content-type", "") else ""
    except Exception:
        return None

    info = HoppedLandingInfo(initial_url=url, final_url=final_url, html_text=html)
    host = urlparse(final_url).netloc.lower()

    if any(d in host for d in ("apps.apple.com", "itunes.apple.com", "play.google.com")):
        info.detected_kind = "app_store"
        info.app_store_url = final_url
        return info

    if not html:
        return info

    soup = BeautifulSoup(html, "lxml")
    if soup.title and soup.title.string:
        info.page_title = soup.title.string.strip()

    # Check meta refresh or inline JS redirect
    meta_refresh = soup.find("meta", attrs={"http-equiv": re.compile(r"refresh", re.I)})
    if meta_refresh and meta_refresh.get("content"):
        m = re.search(r"url=([^\s;\"']+)", str(meta_refresh["content"]), re.I)
        if m:
            redirect_target = urljoin(final_url, m.group(1))
            if redirect_target != final_url:
                info.matched_outbound_urls.append(redirect_target)

    # Collect semantic outbound links (Tier 3 domain heuristic)
    scored_links: list[tuple[int, str]] = []
    for a in soup.find_all("a", href=True):
        href = urljoin(final_url, str(a["href"]).strip())
        if not href.startswith(("http://", "https://")):
            continue
        lhost = urlparse(href).netloc.lower()
        anchor = a.get_text(" ", strip=True).lower()

        if any(d in lhost for d in ("apps.apple.com", "itunes.apple.com", "play.google.com")):
            info.app_store_url = info.app_store_url or href
            scored_links.append((100, href))
            continue

        if any(sd in lhost for sd in SOCIAL_PLATFORM_DOMAINS):
            continue

        score = 10 if lhost != host else 0
        if any(seg in href.lower() for seg in ("/product", "/products/", "/item", "/shop", "/dp/", "/goods")):
            score += 35
        for kw in keyword_hints:
            if kw in href.lower() or kw in anchor:
                score += 25
        if score > 0:
            scored_links.append((score, href))

    scored_links.sort(key=lambda x: x[0], reverse=True)
    seen: set[str] = set()
    for _, link in scored_links:
        if link not in seen:
            seen.add(link)
            info.matched_outbound_urls.append(link)

    # Classify page type: Link-in-bio aggregator vs H5 Lead Form vs Product Page
    if any(ag in host for ag in AGGREGATOR_DOMAINS):
        info.detected_kind = "aggregator"
        return info

    # Detect Finance Microloan / Lead-Gen H5 Form
    inputs = soup.find_all(["input", "select"])
    visible_inputs = [
        inp for inp in inputs if str(inp.get("type", "text")).lower() not in ("hidden", "submit", "button", "search")
    ]
    body_text = soup.get_text(" ", strip=True)[:3000]
    has_loan_or_lead_copy = bool(
        re.search(r"测额|最高可借|获取额度|立即申请|年化利率|验证码|手机号|loan|cash advance|check rate", body_text, re.I)
    )
    if has_loan_or_lead_copy and len(visible_inputs) >= 1:
        info.detected_kind = "h5_lead_form"
        for inp in visible_inputs[:8]:
            label = (
                inp.get("placeholder")
                or inp.get("aria-label")
                or inp.get("name")
                or inp.get("type")
                or "输入项"
            )
            info.h5_form_fields.append(str(label).strip())
        return info

    if re.search(r'"@type"\s*:\s*"Product"', html, re.I) or "/products/" in final_url.lower():
        info.detected_kind = "product_page"

    return info
