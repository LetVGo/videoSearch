from __future__ import annotations

import html
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

import httpx

from videosearch.core.config import settings
from videosearch.core.rate_limiter import AntiCrawlCircuitOpenError, anti_crawl_guard
from videosearch.schemas.domain import RawVideoCandidate

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MOBILE_IOS_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1"
)

_CHALLENGE_PATTERNS: tuple[str, ...] = (
    "verifycenter",
    "sec_verify",
    "captcha-verify",
    "g-recaptcha",
    "cf-turnstile",
    "hcaptcha",
    "访问频次异常",
    "请完成安全验证",
    "拖动滑块",
)


def parse_compact_number(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return int(val)
    s = str(val).strip().replace(",", "").replace("+", "").lower()
    if not s or s in ("-", "n/a", "none", "null"):
        return None
    mult = 1.0
    if s.endswith("亿"):
        mult = 100_000_000.0
        s = s[:-1]
    elif s.endswith("万") or s.endswith("w"):
        mult = 10_000.0
        s = s[:-1]
    elif s.endswith("k"):
        mult = 1_000.0
        s = s[:-1]
    elif s.endswith("m"):
        mult = 1_000_000.0
        s = s[:-1]
    try:
        return int(round(float(s) * mult))
    except ValueError:
        digits = re.sub(r"[^\d]", "", s)
        return int(digits) if digits else None


def detect_anti_bot_challenge(url: str, body_snippet: str = "") -> Optional[str]:
    """Check whether a response URL or HTML snippet indicates a CAPTCHA / anti-bot gate.

    Never attempts to solve or bypass challenges; returns diagnostic reason so callers trip circuit-breaker.
    """
    low_u = (url or "").lower()
    if any(tok in low_u for tok in ("captcha", "verifycenter", "sec_verify", "/login?")):
        return f"目标页面跳转至验证或登录页 ({url[:80]})"
    low_b = (body_snippet or "")[:12000].lower()
    for pat in _CHALLENGE_PATTERNS:
        if pat in low_b and len(low_b) < 45000:
            return f"检测到站点反爬验证挑战 ({pat})"
    return None


def _detect_local_chromium_channel() -> Optional[str]:
    """Prefer installed desktop Chrome or Edge so Playwright needs zero extra browser download."""
    if os.name == "nt":
        chrome_paths = [
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        ]
        if any(p.is_file() for p in chrome_paths):
            return "chrome"
        edge_paths = [
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        ]
        if any(p.is_file() for p in edge_paths):
            return "msedge"
    return None


def _make_httpx_client(target_url: str, headers: dict[str, str], timeout: float = 20.0) -> httpx.Client:
    proxy = settings.get_outbound_proxy(target_url)
    return httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers=headers,
        proxy=proxy,
    )


# ---------------------------------------------------------------------------
# 1. Xiaohongshu (小红书) Self-Owned __INITIAL_STATE__ + Stream Extractor
# ---------------------------------------------------------------------------


def _extract_balanced_json_object(text: str, marker: str) -> Optional[str]:
    idx = text.find(marker)
    if idx == -1:
        return None
    brace_start = text.find("{", idx + len(marker))
    if brace_start == -1:
        return None
    depth = 0
    in_str = False
    esc = False
    for pos in range(brace_start, len(text)):
        ch = text[pos]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[brace_start : pos + 1]
    return None


def parse_xhs_initial_state(
    raw_html: str,
    fallback_url: str = "",
    seed_category: Optional[str] = None,
) -> Optional[RawVideoCandidate]:
    """Extract Xiaohongshu note metadata & watermark-free xhscdn `.mp4` stream from SSR `__INITIAL_STATE__`."""
    if not raw_html:
        return None
    raw_obj = _extract_balanced_json_object(raw_html, "window.__INITIAL_STATE__")
    if not raw_obj:
        return None

    # Sanitize bare JS `undefined` values inside SSR state object
    cleaned_json = re.sub(r":\s*undefined\b", ": null", raw_obj)
    cleaned_json = re.sub(r"\[\s*undefined\b", "[null", cleaned_json)
    try:
        state = json.loads(cleaned_json)
    except Exception:
        return None

    note_obj: Optional[dict[str, Any]] = None
    detail_map = ((state.get("note") or {}).get("noteDetailMap")) or {}
    if isinstance(detail_map, dict):
        for entry in detail_map.values():
            if isinstance(entry, dict) and isinstance(entry.get("note"), dict) and entry["note"].get("noteId"):
                note_obj = entry["note"]
                break

    if not note_obj:
        mobile_note = (((state.get("noteData") or {}).get("data") or {}).get("noteData"))
        if isinstance(mobile_note, dict) and (mobile_note.get("noteId") or mobile_note.get("title")):
            note_obj = mobile_note

    if not note_obj:
        return None

    note_id = str(note_obj.get("noteId") or "").strip()
    if not note_id and fallback_url:
        m = re.search(r"/(?:explore|discovery/item)/([0-9a-fA-F]{16,32})", fallback_url)
        note_id = m.group(1) if m else ""
    if not note_id:
        return None

    title = str(note_obj.get("title") or "").strip()
    desc = str(note_obj.get("desc") or "").strip()
    display_title = title or (desc.splitlines()[0][:80] if desc else f"小红书笔记 #{note_id}")

    # Extract watermark-free H.264/H.265 master MP4 stream
    mp4_url: Optional[str] = None
    dur_sec: Optional[float] = None
    video_info = note_obj.get("video") or {}
    if isinstance(video_info, dict):
        media = video_info.get("media") or {}
        stream = media.get("stream") or {}
        for codec in ("h264", "h265", "av1"):
            tracks = stream.get(codec)
            if isinstance(tracks, list) and tracks:
                best = tracks[0]
                if isinstance(best, dict):
                    mp4_url = str(best.get("masterUrl") or "").strip() or None
                    if not mp4_url:
                        backups = best.get("backupUrls")
                        if isinstance(backups, list) and backups:
                            mp4_url = str(backups[0]).strip() or None
                    if best.get("duration"):
                        dur_sec = round(float(best["duration"]) / 1000.0, 2) if float(best["duration"]) > 900 else float(best["duration"])
                if mp4_url:
                    break
        if not mp4_url:
            origin_key = ((video_info.get("consumer") or {}).get("originVideoKey")) or ""
            if origin_key:
                mp4_url = f"https://sns-video-bd.xhscdn.com/{str(origin_key).lstrip('/')}"

    if mp4_url and mp4_url.startswith("http://"):
        mp4_url = "https://" + mp4_url[len("http://") :]

    cover_url: Optional[str] = None
    img_list = note_obj.get("imageList") or []
    if isinstance(img_list, list) and img_list and isinstance(img_list[0], dict):
        cover_url = str(img_list[0].get("urlDefault") or img_list[0].get("url") or "").strip() or None
        if cover_url and cover_url.startswith("http://"):
            cover_url = "https://" + cover_url[len("http://") :]

    interact = note_obj.get("interactInfo") or {}
    likes = parse_compact_number(interact.get("likedCount"))
    favorites = parse_compact_number(interact.get("collectedCount"))
    comments = parse_compact_number(interact.get("commentCount"))
    shares = parse_compact_number(interact.get("shareCount"))

    user = note_obj.get("user") or {}
    uid = str(user.get("userId") or user.get("id") or "unknown").strip()
    nickname = str(user.get("nickname") or "小红书创作者").strip()
    avatar = str(user.get("avatar") or "").strip() or None

    pub_dt: Optional[datetime] = None
    ts_ms = note_obj.get("time") or note_obj.get("lastUpdateTime")
    if ts_ms:
        try:
            ts_val = float(ts_ms)
            if ts_val > 1e11:
                ts_val /= 1000.0
            pub_dt = datetime.fromtimestamp(ts_val, tz=timezone.utc)
        except Exception:
            pass

    src_url = fallback_url or f"https://www.xiaohongshu.com/explore/{note_id}"
    return RawVideoCandidate(
        platform="xiaohongshu",
        platform_video_id=note_id,
        source_url=src_url,
        download_url=mp4_url,
        title=display_title[:220],
        description=desc or display_title,
        duration_sec=dur_sec,
        cover_image_url=cover_url,
        creator_id=uid,
        creator_name=nickname,
        creator_profile_url=f"https://www.xiaohongshu.com/user/profile/{uid}" if uid != "unknown" else None,
        creator_avatar_url=avatar,
        traffic_type="organic_viral",
        seed_category=seed_category,
        likes=likes,
        favorites=favorites,
        comments=comments,
        shares=shares,
        published_at=pub_dt,
    )


def resolve_xiaohongshu_url(
    url: str,
    seed_category: Optional[str] = None,
) -> Optional[RawVideoCandidate]:
    """Self-owned Xiaohongshu single-note resolver (`xhslink.com` or `xiaohongshu.com/explore/...`)."""
    anti_crawl_guard.acquire("xiaohongshu.com")
    headers = {
        "User-Agent": DESKTOP_UA,
        "Referer": "https://www.xiaohongshu.com/",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    try:
        with _make_httpx_client(url, headers=headers, timeout=18.0) as client:
            resp = client.get(url)
            final_url = str(resp.url)
            if resp.status_code in (429, 461):
                anti_crawl_guard.report_block_or_challenge("xiaohongshu.com", f"HTTP {resp.status_code}")
                return None
            challenge = detect_anti_bot_challenge(final_url, resp.text)
            if challenge:
                anti_crawl_guard.report_block_or_challenge("xiaohongshu.com", challenge)
                return None
            cand = parse_xhs_initial_state(resp.text, fallback_url=final_url, seed_category=seed_category)
            if cand:
                anti_crawl_guard.report_success("xiaohongshu.com")
                return cand
    except AntiCrawlCircuitOpenError:
        raise
    except Exception:
        pass

    return _resolve_xhs_via_playwright(url, seed_category=seed_category)


def _resolve_xhs_via_playwright(
    url: str,
    seed_category: Optional[str] = None,
) -> Optional[RawVideoCandidate]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None

    anti_crawl_guard.acquire("xiaohongshu.com")
    channel = _detect_local_chromium_channel()
    captured_mp4: list[str] = []

    try:
        with sync_playwright() as p:
            launch_kwargs: dict[str, Any] = {"headless": True}
            if channel:
                launch_kwargs["channel"] = channel
            browser = p.chromium.launch(**launch_kwargs)
            try:
                context = browser.new_context(user_agent=DESKTOP_UA, locale="zh-CN")
                page = context.new_page()

                def _on_resp(resp: Any) -> None:
                    r_url = resp.url
                    if "xhscdn.com" in r_url and (".mp4" in r_url or "/stream/" in r_url):
                        captured_mp4.append(r_url)

                page.on("response", _on_resp)
                page.goto(url, wait_until="domcontentloaded", timeout=22000)
                page.wait_for_timeout(2200)
                html_content = page.content()
                final_url = page.url

                challenge = detect_anti_bot_challenge(final_url, html_content)
                if challenge:
                    anti_crawl_guard.report_block_or_challenge("xiaohongshu.com", challenge)
                    return None

                cand = parse_xhs_initial_state(html_content, fallback_url=final_url, seed_category=seed_category)
                if cand:
                    if not cand.download_url and captured_mp4:
                        cand.download_url = captured_mp4[0]
                    anti_crawl_guard.report_success("xiaohongshu.com")
                    return cand
            finally:
                browser.close()
    except AntiCrawlCircuitOpenError:
        raise
    except Exception:
        return None
    return None


# ---------------------------------------------------------------------------
# 2. Douyin & TikTok (Free Open-Source API + Self-Owned SSR/Playwright Route)
# ---------------------------------------------------------------------------


def parse_douyin_aweme_item(
    aweme: dict[str, Any],
    platform: str = "douyin",
    fallback_url: str = "",
    seed_category: Optional[str] = None,
) -> Optional[RawVideoCandidate]:
    """Parse standard Douyin/TikTok `aweme_detail` JSON into RawVideoCandidate with watermark-free `.mp4`."""
    if not isinstance(aweme, dict):
        return None
    aweme_id = str(aweme.get("aweme_id") or aweme.get("id") or "").strip()
    if not aweme_id:
        return None

    desc = str(aweme.get("desc") or aweme.get("caption") or "").strip()
    author = aweme.get("author") or {}
    uid = str(author.get("sec_uid") or author.get("uid") or author.get("unique_id") or "unknown").strip()
    nickname = str(author.get("nickname") or author.get("unique_id") or "Creator").strip()
    followers = parse_compact_number(author.get("follower_count"))

    stats = aweme.get("statistics") or aweme.get("stats") or {}
    views = parse_compact_number(stats.get("play_count") or stats.get("playCount"))
    likes = parse_compact_number(stats.get("digg_count") or stats.get("diggCount"))
    favorites = parse_compact_number(stats.get("collect_count") or stats.get("collectCount"))
    comments = parse_compact_number(stats.get("comment_count") or stats.get("commentCount"))
    shares = parse_compact_number(stats.get("share_count") or stats.get("shareCount"))

    video = aweme.get("video") or {}
    mp4_url: Optional[str] = None
    for addr_key in ("play_addr_h264", "play_addr", "download_addr"):
        addr = video.get(addr_key)
        if isinstance(addr, dict):
            u_list = addr.get("url_list") or addr.get("urlList") or []
            if isinstance(u_list, list):
                for candidate_u in u_list:
                    cu = str(candidate_u).replace("/playwm/", "/play/")
                    if cu.startswith("http"):
                        mp4_url = cu
                        break
        if mp4_url:
            break
    if not mp4_url and isinstance(video.get("playAddr"), str) and video["playAddr"].startswith("http"):
        mp4_url = str(video["playAddr"]).replace("/playwm/", "/play/")

    dur_raw = video.get("duration") or aweme.get("duration")
    dur_sec: Optional[float] = None
    if dur_raw:
        d_f = float(dur_raw)
        dur_sec = round(d_f / 1000.0, 2) if d_f > 900 else d_f

    cover_url: Optional[str] = None
    cover_obj = video.get("cover") or video.get("origin_cover") or {}
    if isinstance(cover_obj, dict):
        c_list = cover_obj.get("url_list") or []
        if isinstance(c_list, list) and c_list:
            cover_url = str(c_list[0])

    pub_dt: Optional[datetime] = None
    if aweme.get("create_time") or aweme.get("createTime"):
        try:
            pub_dt = datetime.fromtimestamp(float(aweme.get("create_time") or aweme.get("createTime")), tz=timezone.utc)
        except Exception:
            pass

    if platform == "tiktok":
        unique_id = author.get("uniqueId") or author.get("unique_id") or uid
        src_url = fallback_url or f"https://www.tiktok.com/@{unique_id}/video/{aweme_id}"
        prof_url = f"https://www.tiktok.com/@{unique_id}"
    else:
        src_url = fallback_url or f"https://www.douyin.com/video/{aweme_id}"
        prof_url = f"https://www.douyin.com/user/{uid}" if uid != "unknown" else None

    return RawVideoCandidate(
        platform=platform,
        platform_video_id=aweme_id,
        source_url=src_url,
        download_url=mp4_url,
        title=(desc[:180] if desc else f"{platform} #{aweme_id}"),
        description=desc or None,
        duration_sec=dur_sec,
        cover_image_url=cover_url,
        creator_id=uid,
        creator_name=nickname,
        creator_profile_url=prof_url,
        follower_count=followers,
        traffic_type="organic_viral",
        seed_category=seed_category,
        views=views,
        likes=likes,
        favorites=favorites,
        comments=comments,
        shares=shares,
        published_at=pub_dt,
    )


def resolve_douyin_or_tiktok_url(
    url: str,
    seed_category: Optional[str] = None,
) -> Optional[RawVideoCandidate]:
    """Dual-track resolver for Douyin & TikTok:
    1. Free self-hosted `Evil0ctal/Douyin_TikTok_Download_API` or `TikHub` when configured in `.env`.
    2. Self-owned zero-key route (`iesdouyin` SSR `_ROUTER_DATA` + headless Playwright XHR stream capture).
    """
    is_tiktok = "tiktok.com" in url.lower()
    plat = "tiktok" if is_tiktok else "douyin"
    domain = "tiktok.com" if is_tiktok else "douyin.com"

    # Route 1A: Free Open-Source Evil0ctal/Douyin_TikTok_Download_API
    if settings.douyin_api_base_url:
        try:
            api_u = settings.douyin_api_base_url.rstrip("/") + "/api/hybrid/video_data"
            with httpx.Client(timeout=20.0) as client:
                r = client.get(api_u, params={"url": url, "minimal": "false"})
                if r.status_code == 200:
                    payload = r.json().get("data") or {}
                    cand = parse_douyin_aweme_item(payload, platform=plat, fallback_url=url, seed_category=seed_category)
                    if cand:
                        return cand
        except Exception:
            pass

    # Route 1B: TikHub API (optional)
    if settings.tikhub_api_key:
        try:
            with httpx.Client(
                timeout=20.0,
                headers={"Authorization": f"Bearer {settings.tikhub_api_key}"},
            ) as client:
                r = client.get(
                    "https://api.tikhub.io/api/v1/hybrid/video_data",
                    params={"url": url, "minimal": "false"},
                )
                if r.status_code == 200:
                    payload = r.json().get("data") or {}
                    cand = parse_douyin_aweme_item(payload, platform=plat, fallback_url=url, seed_category=seed_category)
                    if cand:
                        return cand
        except Exception:
            pass

    # Route 2: Self-Owned Zero-Key Engine
    anti_crawl_guard.acquire(domain)
    if is_tiktok:
        from videosearch.connectors.sources import YtDlpUniversalConnector

        cand = YtDlpUniversalConnector().fetch_single_url(url, seed_category=seed_category)
        if cand:
            anti_crawl_guard.report_success(domain)
            return cand

    # Resolve Douyin shortlink / extract aweme_id
    aweme_id = _extract_douyin_aweme_id(url)
    if not aweme_id and not is_tiktok:
        try:
            with _make_httpx_client(url, headers={"User-Agent": MOBILE_IOS_UA}, timeout=15.0) as client:
                r = client.get(url)
                aweme_id = _extract_douyin_aweme_id(str(r.url))
        except Exception:
            pass

    # Try mobile share SSR `window._ROUTER_DATA` first (lightweight, zero headless browser)
    if aweme_id and not is_tiktok:
        share_url = f"https://www.iesdouyin.com/share/video/{aweme_id}/"
        try:
            with _make_httpx_client(
                share_url,
                headers={"User-Agent": MOBILE_IOS_UA, "Referer": "https://www.douyin.com/"},
                timeout=18.0,
            ) as client:
                r = client.get(share_url)
                raw_router = _extract_balanced_json_object(r.text, "window._ROUTER_DATA")
                if raw_router:
                    router_obj = json.loads(raw_router)
                    loader = router_obj.get("loaderData") or {}
                    for v in loader.values():
                        if isinstance(v, dict):
                            items = ((v.get("videoInfoRes") or {}).get("item_list")) or []
                            if items and isinstance(items[0], dict):
                                cand = parse_douyin_aweme_item(
                                    items[0],
                                    platform="douyin",
                                    fallback_url=f"https://www.douyin.com/video/{aweme_id}",
                                    seed_category=seed_category,
                                )
                                if cand:
                                    anti_crawl_guard.report_success("douyin.com")
                                    return cand
        except Exception:
            pass

    # Fallback to Playwright XHR & <video> stream capture
    target_u = f"https://www.douyin.com/video/{aweme_id}" if (aweme_id and not is_tiktok) else url
    return _resolve_douyin_tiktok_via_playwright(target_u, platform=plat, seed_category=seed_category)


def _extract_douyin_aweme_id(url: str) -> Optional[str]:
    m = re.search(r"/(?:video|note)/(\d{15,22})", url)
    if m:
        return m.group(1)
    qs = parse_qs(urlparse(url).query)
    if "modal_id" in qs and qs["modal_id"][0].isdigit():
        return qs["modal_id"][0]
    return None


def _resolve_douyin_tiktok_via_playwright(
    url: str,
    platform: str,
    seed_category: Optional[str] = None,
) -> Optional[RawVideoCandidate]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None

    domain = "tiktok.com" if platform == "tiktok" else "douyin.com"
    proxy = settings.get_outbound_proxy(url)
    channel = _detect_local_chromium_channel()
    captured_aweme: list[dict[str, Any]] = []
    captured_mp4: list[str] = []

    try:
        with sync_playwright() as p:
            launch_kwargs: dict[str, Any] = {"headless": True}
            if channel:
                launch_kwargs["channel"] = channel
            if proxy:
                launch_kwargs["proxy"] = {"server": proxy}
            browser = p.chromium.launch(**launch_kwargs)
            try:
                context = browser.new_context(user_agent=DESKTOP_UA, locale="zh-CN")
                page = context.new_page()

                def _on_resp(resp: Any) -> None:
                    ru = resp.url
                    if "/aweme/v1/web/aweme/detail" in ru or "/api/item/detail" in ru:
                        try:
                            data = resp.json()
                            detail = data.get("aweme_detail") or ((data.get("itemInfo") or {}).get("itemStruct"))
                            if isinstance(detail, dict):
                                captured_aweme.append(detail)
                        except Exception:
                            pass
                    elif any(cdn in ru for cdn in ("douyinvod.com", "tiktokcdn.com", "bytevcloudcdn.com")):
                        if resp.status in (200, 206):
                            captured_mp4.append(ru)

                page.on("response", _on_resp)
                page.goto(url, wait_until="domcontentloaded", timeout=25000)
                page.wait_for_timeout(2800)

                challenge = detect_anti_bot_challenge(page.url, page.content()[:10000])
                if challenge and not captured_aweme and not captured_mp4:
                    anti_crawl_guard.report_block_or_challenge(domain, challenge)
                    return None

                if captured_aweme:
                    cand = parse_douyin_aweme_item(
                        captured_aweme[0], platform=platform, fallback_url=url, seed_category=seed_category
                    )
                    if cand:
                        if not cand.download_url and captured_mp4:
                            cand.download_url = captured_mp4[0]
                        anti_crawl_guard.report_success(domain)
                        return cand

                # DOM fallback if XHR wasn't intercepted
                dom_info = page.evaluate(
                    """() => {
                        const v = document.querySelector('video');
                        const src = v ? (v.currentSrc || v.src || (v.querySelector('source') && v.querySelector('source').src)) : '';
                        return { title: document.title || '', videoSrc: src || '' };
                    }"""
                )
                v_src = str((dom_info or {}).get("videoSrc") or "") or (captured_mp4[0] if captured_mp4 else "")
                if v_src.startswith("http"):
                    vid = _extract_douyin_aweme_id(url) or f"{platform}_{abs(hash(url)) % 1000000}"
                    title = re.sub(r"\s*-\s*抖音.*$", "", str((dom_info or {}).get("title") or "")).strip()
                    anti_crawl_guard.report_success(domain)
                    return RawVideoCandidate(
                        platform=platform,
                        platform_video_id=vid,
                        source_url=url,
                        download_url=v_src,
                        title=title or f"{platform} #{vid}",
                        description=title or None,
                        creator_id="unknown",
                        creator_name=platform.capitalize(),
                        traffic_type="organic_viral",
                        seed_category=seed_category,
                    )
            finally:
                browser.close()
    except AntiCrawlCircuitOpenError:
        raise
    except Exception:
        return None
    return None


# ---------------------------------------------------------------------------
# 3. Public Search Discovery Fallback (When OpenCLI Chrome Bridge is Offline)
# ---------------------------------------------------------------------------


def discover_social_urls_via_public_search(
    platform: str,
    query: str,
    limit: int = 5,
) -> list[str]:
    """Zero-login public web index search fallback for `xiaohongshu`, `douyin`, and `tiktok`."""
    site_filter = {
        "xiaohongshu": "site:xiaohongshu.com/explore",
        "douyin": "site:douyin.com/video",
        "tiktok": "site:tiktok.com",
    }.get(platform)
    if not site_filter:
        return []

    search_q = f"{site_filter} {query}"
    ddg_url = f"https://html.duckduckgo.com/html/?q={quote(search_q)}"
    headers = {"User-Agent": DESKTOP_UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    found: list[str] = []

    try:
        anti_crawl_guard.acquire("duckduckgo.com")
        with _make_httpx_client(ddg_url, headers=headers, timeout=16.0) as client:
            resp = client.get(ddg_url)
            if resp.status_code == 200:
                for m in re.finditer(r'uddg=([^"&]+)', resp.text):
                    decoded = html.unescape(unquote(m.group(1)))
                    if _matches_platform_video_url(platform, decoded) and decoded not in found:
                        found.append(decoded)
                    if len(found) >= limit:
                        return found
    except Exception:
        pass

    # Secondary fallback: Bing HTML search
    bing_url = f"https://www.bing.com/search?q={quote(search_q)}"
    try:
        anti_crawl_guard.acquire("bing.com")
        with _make_httpx_client(bing_url, headers=headers, timeout=16.0) as client:
            resp = client.get(bing_url)
            if resp.status_code == 200:
                for m in re.finditer(r'href="(https?://[^"]+)"', resp.text):
                    u = html.unescape(m.group(1))
                    if _matches_platform_video_url(platform, u) and u not in found:
                        found.append(u)
                    if len(found) >= limit:
                        break
    except Exception:
        pass

    return found


def _matches_platform_video_url(platform: str, url: str) -> bool:
    low = url.lower()
    if platform == "xiaohongshu":
        return "xiaohongshu.com/explore/" in low or "xiaohongshu.com/discovery/item/" in low
    if platform == "douyin":
        return "douyin.com/video/" in low
    if platform == "tiktok":
        return "tiktok.com/@" in low and "/video/" in low
    return False


# ---------------------------------------------------------------------------
# 4. Playwright Public Ad Library Network Interceptor (Meta Ads & TikTok Ads)
# ---------------------------------------------------------------------------


def capture_page_html_and_streams_via_playwright(
    url: str,
    domain_key: str,
    wait_ms: int = 4000,
) -> tuple[str, list[str]]:
    """Render public ad library page via local Chrome/Edge + outbound proxy, returning `(html_and_xhr_blob, mp4_urls)`."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return "", []

    anti_crawl_guard.acquire(domain_key)
    proxy = settings.get_outbound_proxy(url)
    channel = _detect_local_chromium_channel()
    xhr_chunks: list[str] = []
    mp4_urls: list[str] = []

    try:
        with sync_playwright() as p:
            launch_kwargs: dict[str, Any] = {"headless": True}
            if channel:
                launch_kwargs["channel"] = channel
            if proxy:
                launch_kwargs["proxy"] = {"server": proxy}
            browser = p.chromium.launch(**launch_kwargs)
            try:
                context = browser.new_context(user_agent=DESKTOP_UA, locale="en-US")
                page = context.new_page()

                def _on_resp(resp: Any) -> None:
                    ru = resp.url
                    ct = (resp.headers.get("content-type") or "").lower()
                    if ("graphql" in ru or "creative_radar_api" in ru or "top_ads" in ru) and resp.status == 200:
                        try:
                            txt = resp.text()
                            if txt and len(txt) < 2_500_000:
                                xhr_chunks.append(txt)
                        except Exception:
                            pass
                    elif ("video" in ct or ".mp4" in ru or "fbcdn.net" in ru) and ".mp4" in ru:
                        if ru not in mp4_urls:
                            mp4_urls.append(ru)

                page.on("response", _on_resp)
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(wait_ms)

                dom_videos = page.evaluate(
                    """() => Array.from(document.querySelectorAll('video'))
                        .map(v => v.currentSrc || v.src || '')
                        .filter(u => u && u.startsWith('http'))"""
                )
                for dv in dom_videos or []:
                    if dv not in mp4_urls:
                        mp4_urls.append(dv)

                html_doc = page.content()
                challenge = detect_anti_bot_challenge(page.url, html_doc[:10000])
                if challenge and not xhr_chunks and not mp4_urls:
                    anti_crawl_guard.report_block_or_challenge(domain_key, challenge)
                    return "", []

                anti_crawl_guard.report_success(domain_key)
                combined = html_doc + "\n" + "\n".join(xhr_chunks)
                return combined, mp4_urls
            finally:
                browser.close()
    except AntiCrawlCircuitOpenError:
        raise
    except Exception:
        return "", []


# ---------------------------------------------------------------------------
# 5. Unified Single-URL Resolver (Supports All Platforms in `ingest-url`)
# ---------------------------------------------------------------------------


def resolve_any_single_video_url(
    url: str,
    seed_category: Optional[str] = None,
) -> Optional[RawVideoCandidate]:
    """Route any pasted video URL to its optimal platform resolver."""
    low = url.strip().lower()
    if any(k in low for k in ("xiaohongshu.com", "xhslink.com")):
        return resolve_xiaohongshu_url(url, seed_category=seed_category)
    if any(k in low for k in ("douyin.com", "iesdouyin.com")):
        return resolve_douyin_or_tiktok_url(url, seed_category=seed_category)
    if "tiktok.com" in low:
        return resolve_douyin_or_tiktok_url(url, seed_category=seed_category)
    if "facebook.com/ads/library" in low:
        from videosearch.connectors.opencli_and_ads import MetaAdLibraryConnector

        blob, mp4s = capture_page_html_and_streams_via_playwright(url, domain_key="facebook.com")
        cands = MetaAdLibraryConnector.parse_meta_relay_payload(blob, limit=1, seed_category=seed_category)
        if cands:
            if not cands[0].download_url and mp4s:
                cands[0].download_url = mp4s[0]
            return cands[0]
    if "bilibili.com/video/" in low or "b23.tv/" in low:
        from videosearch.connectors.sources import BilibiliPublicConnector

        m = re.search(r"(BV[0-9A-Za-z]{10})", url)
        if m:
            conn = BilibiliPublicConnector()
            with _make_httpx_client(
                url,
                headers={"User-Agent": DESKTOP_UA, "Referer": "https://www.bilibili.com/"},
                timeout=15.0,
            ) as client:
                cand = conn._enrich_bvid_detail(client, m.group(1), {}, seed_category=seed_category)
                if cand:
                    return cand

    from videosearch.connectors.sources import YtDlpUniversalConnector

    return YtDlpUniversalConnector().fetch_single_url(url, seed_category=seed_category)
