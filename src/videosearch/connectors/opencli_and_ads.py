from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlparse

import httpx

from videosearch.connectors.stream_resolvers import (
    capture_page_html_and_streams_via_playwright,
    discover_social_urls_via_public_search,
    parse_compact_number,
    resolve_douyin_or_tiktok_url,
    resolve_xiaohongshu_url,
)
from videosearch.core.config import settings
from videosearch.core.rate_limiter import AntiCrawlCircuitOpenError, anti_crawl_guard
from videosearch.schemas.domain import RawVideoCandidate

_OPENCLI_BRIDGE_OFFLINE_UNTIL: float = 0.0


def parse_compact_count(val: Any) -> Optional[int]:
    """Parse Chinese/English compact metric strings like '12.5万', '1.3亿', '45.2K', '1.2M', '12,340' into int."""
    return parse_compact_number(val)


def find_opencli_executable() -> Optional[str]:
    found = shutil.which("opencli") or shutil.which("opencli.cmd")
    if found:
        return found
    win_npm = Path.home() / "AppData" / "Roaming" / "npm" / "opencli.CMD"
    return str(win_npm) if win_npm.is_file() else None


def is_opencli_bridge_offline() -> bool:
    return time.monotonic() < _OPENCLI_BRIDGE_OFFLINE_UNTIL


def run_opencli_command(args: list[str], timeout_sec: int = 18) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Invoke local OpenCLI adapter (`-f json`) with fast Browser-Bridge circuit-breaker."""
    global _OPENCLI_BRIDGE_OFFLINE_UNTIL

    if is_opencli_bridge_offline():
        return [], "OpenCLI Chrome 扩展当前未连接，已自动切换至自研无头解析路线"

    exe = find_opencli_executable()
    if not exe:
        return [], "未检测到本机 opencli，已自动切换至自研解析路线"

    cmd = [exe, *args, "-f", "json"]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        _OPENCLI_BRIDGE_OFFLINE_UNTIL = time.monotonic() + 180.0
        return [], "opencli 桥接超时，已自动熔断并切换至自研无头解析路线"
    except Exception as exc:
        return [], f"opencli 调用异常: {exc}"

    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    if proc.returncode == 69 or "BROWSER_CONNECT" in combined or "extension not connected" in combined.lower():
        _OPENCLI_BRIDGE_OFFLINE_UNTIL = time.monotonic() + 180.0
        return [], "OpenCLI Browser Bridge 未连接（Chrome 未开启扩展），已自动切换至自研解析路线"
    if "AUTH_REQUIRED" in combined or "not logged in" in combined.lower():
        return [], "OpenCLI 会话未登录对应平台 (AUTH_REQUIRED)，已尝试自研公开路线补位"

    raw = (proc.stdout or "").strip()
    if not raw:
        return [], (proc.stderr or "").strip() or None

    start_arr = raw.find("[")
    start_obj = raw.find("{")
    try:
        if start_arr != -1 and (start_obj == -1 or start_arr < start_obj):
            end_arr = raw.rfind("]")
            if end_arr > start_arr:
                parsed = json.loads(raw[start_arr : end_arr + 1])
                return (parsed if isinstance(parsed, list) else []), None
        if start_obj != -1:
            end_obj = raw.rfind("}")
            if end_obj > start_obj:
                obj = json.loads(raw[start_obj : end_obj + 1])
                if isinstance(obj, list):
                    return obj, None
                if isinstance(obj, dict):
                    for key in ("items", "results", "data", "notes", "videos"):
                        if isinstance(obj.get(key), list):
                            return obj[key], None
                    return [obj], None
    except Exception as exc:
        return [], f"opencli JSON 解析失败: {exc}"
    return [], None


class OpenCLISocialConnector:
    """Dual-engine social connector for Xiaohongshu, Douyin, and TikTok:
    - Tier 1: Local OpenCLI Browser Bridge when active (zero signature reverse-engineering).
    - Tier 2: Self-owned SSR/__INITIAL_STATE__/Playwright stream resolver + public index discovery fallback.
    """

    def __init__(self, platform: str = "douyin") -> None:
        self.platform = platform.lower()  # douyin | xiaohongshu | tiktok
        self.name = f"social_{self.platform}"
        self.last_diagnostic: Optional[str] = None

    def discover(
        self,
        query: str,
        limit: int = 8,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]:
        if self.platform not in ("douyin", "xiaohongshu", "tiktok"):
            raise ValueError(f"Unsupported social platform: {self.platform}")

        domain_key = f"{self.platform}.com"
        anti_crawl_guard.acquire(domain_key)

        # 1. Try OpenCLI first if Browser Bridge is online
        rows, err = run_opencli_command(
            [self.platform, "search", query, "--limit", str(limit), "--window", "background"],
            timeout_sec=18,
        )
        self.last_diagnostic = err

        candidates: list[RawVideoCandidate] = []
        if rows:
            for idx, row in enumerate(rows[:limit], start=1):
                cand = self._map_row(row, idx, seed_category=seed_category)
                if cand:
                    if self.platform == "xiaohongshu" and len(candidates) < 4 and cand.source_url.startswith("http"):
                        self._enrich_xhs_note_and_stream(cand)
                    elif self.platform in ("douyin", "tiktok") and len(candidates) < 3 and cand.source_url.startswith("http"):
                        self._enrich_douyin_tiktok_stream(cand)
                    candidates.append(cand)
            if candidates:
                anti_crawl_guard.report_success(domain_key)
                return candidates

        # 2. Self-Owned Fallback Route when OpenCLI Bridge is offline or unauthenticated
        return self._discover_via_self_owned_route(query, limit=limit, seed_category=seed_category)

    def _discover_via_self_owned_route(
        self,
        query: str,
        limit: int = 6,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]:
        discovered_urls = discover_social_urls_via_public_search(self.platform, query, limit=limit)
        out: list[RawVideoCandidate] = []
        for u in discovered_urls:
            try:
                if self.platform == "xiaohongshu":
                    cand = resolve_xiaohongshu_url(u, seed_category=seed_category)
                else:
                    cand = resolve_douyin_or_tiktok_url(u, seed_category=seed_category)
                if cand:
                    out.append(cand)
            except AntiCrawlCircuitOpenError as exc:
                self.last_diagnostic = str(exc)
                break
            except Exception:
                continue

        if not out and not self.last_diagnostic:
            self.last_diagnostic = (
                f"{self.platform} 站内搜索需登录态；如需批量站内搜索，请打开桌面 Chrome 并启用 OpenCLI 扩展，或直接粘贴单视频分享链接直采。"
            )
        return out

    def _map_row(
        self,
        row: dict[str, Any],
        rank_idx: int,
        seed_category: Optional[str] = None,
    ) -> Optional[RawVideoCandidate]:
        url = str(row.get("url") or row.get("link") or "").strip()
        title = str(row.get("title") or row.get("desc") or "").strip()
        if not url and not title:
            return None

        author = str(row.get("author") or row.get("nickname") or "Unknown").strip()
        vid_id = self._extract_video_id(url, fallback=f"{self.platform}_{rank_idx}_{abs(hash(title)) % 100000}")

        views = parse_compact_count(row.get("plays") or row.get("views") or row.get("view_count"))
        likes = parse_compact_count(row.get("likes") or row.get("liked_count") or row.get("digg_count"))
        comments = parse_compact_count(row.get("comments") or row.get("comment_count"))
        shares = parse_compact_count(row.get("shares") or row.get("share_count"))
        favorites = parse_compact_count(row.get("favorites") or row.get("collected_count") or row.get("collect_count"))

        creator_url = str(row.get("author_url") or row.get("profile_url") or "").strip() or None
        if not creator_url and self.platform == "tiktok" and author.startswith("@"):
            creator_url = f"https://www.tiktok.com/{author}"

        return RawVideoCandidate(
            platform=self.platform,
            platform_video_id=vid_id,
            source_url=url or f"https://www.{self.platform}.com/",
            title=title[:220] or f"{self.platform} #{vid_id}",
            description=str(row.get("desc") or title or "").strip() or None,
            creator_id=str(row.get("author_id") or row.get("user_id") or author),
            creator_name=author,
            creator_profile_url=creator_url,
            traffic_type="organic_viral",
            seed_category=seed_category,
            views=views,
            likes=likes,
            favorites=favorites,
            comments=comments,
            shares=shares,
        )

    def _enrich_xhs_note_and_stream(self, cand: RawVideoCandidate) -> None:
        # First try self-owned __INITIAL_STATE__ stream parser to capture direct xhscdn .mp4
        try:
            resolved = resolve_xiaohongshu_url(cand.source_url, seed_category=cand.seed_category)
            if resolved:
                cand.download_url = resolved.download_url or cand.download_url
                cand.description = resolved.description or cand.description
                cand.favorites = resolved.favorites if resolved.favorites is not None else cand.favorites
                cand.comments = resolved.comments if resolved.comments is not None else cand.comments
                cand.creator_profile_url = resolved.creator_profile_url or cand.creator_profile_url
                if cand.download_url:
                    return
        except Exception:
            pass

        if "xsec_token=" in cand.source_url and not is_opencli_bridge_offline():
            detail_rows, _ = run_opencli_command(
                ["xiaohongshu", "note", cand.source_url, "--window", "background"],
                timeout_sec=18,
            )
            if detail_rows:
                d = detail_rows[0]
                body = str(d.get("content") or d.get("desc") or "").strip()
                if body:
                    cand.description = body
                favs = parse_compact_count(d.get("collected_count") or d.get("favorites") or d.get("collects"))
                if favs is not None:
                    cand.favorites = favs
                uid = str(d.get("user_id") or d.get("author_id") or "").strip()
                if uid:
                    cand.creator_id = uid
                    cand.creator_profile_url = f"https://www.xiaohongshu.com/user/profile/{uid}"

    def _enrich_douyin_tiktok_stream(self, cand: RawVideoCandidate) -> None:
        try:
            resolved = resolve_douyin_or_tiktok_url(cand.source_url, seed_category=cand.seed_category)
            if resolved and resolved.download_url:
                cand.download_url = resolved.download_url
                cand.duration_sec = resolved.duration_sec or cand.duration_sec
        except Exception:
            pass

    @staticmethod
    def _extract_video_id(url: str, fallback: str) -> str:
        if not url:
            return fallback
        m = re.search(r"/(?:video|note|explore|item)/([A-Za-z0-9_-]{8,})", url)
        if m:
            return m.group(1)
        path_tail = urlparse(url).path.rstrip("/").split("/")[-1]
        return path_tail if len(path_tail) >= 6 else fallback


class MetaAdLibraryConnector:
    """Public Meta Ad Library video creative connector (SSR + Self-Owned Playwright GraphQL/<video> stream capture)."""

    name = "meta_ad_library"

    def __init__(self, country: str = "US") -> None:
        self.country = country.upper()
        self.last_diagnostic: Optional[str] = None

    def discover(
        self,
        query: str,
        limit: int = 8,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]:
        ad_lib_url = (
            f"https://www.facebook.com/ads/library/?active_status=active&ad_type=all"
            f"&country={self.country}&q={quote(query)}&media_type=video"
        )
        html_or_json, captured_mp4s = self._fetch_page_payload(ad_lib_url)
        if not html_or_json and not captured_mp4s:
            return []
        cands = self.parse_meta_relay_payload(html_or_json, limit=limit, seed_category=seed_category)
        for idx, cand in enumerate(cands):
            if not cand.download_url and idx < len(captured_mp4s):
                cand.download_url = captured_mp4s[idx]
        return cands

    def _fetch_page_payload(self, url: str) -> tuple[str, list[str]]:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }
        proxy = settings.get_outbound_proxy(url)
        try:
            anti_crawl_guard.acquire("facebook.com")
            with httpx.Client(timeout=18.0, follow_redirects=True, headers=headers, proxy=proxy) as client:
                r = client.get(url)
                if r.status_code == 200 and "ad_archive_id" in r.text:
                    anti_crawl_guard.report_success("facebook.com")
                    return r.text, []
        except AntiCrawlCircuitOpenError as exc:
            self.last_diagnostic = str(exc)
            return "", []
        except Exception:
            pass

        # Self-Owned Playwright GraphQL + <video> network interceptor (zero login required on Meta Ad Library)
        try:
            blob, mp4s = capture_page_html_and_streams_via_playwright(url, domain_key="facebook.com", wait_ms=5000)
            if blob or mp4s:
                return blob, mp4s
        except AntiCrawlCircuitOpenError as exc:
            self.last_diagnostic = str(exc)
            return "", []

        # Final fallback: OpenCLI browser session (with required `<session>` positional & clean tab close)
        exe = find_opencli_executable()
        if exe and not is_opencli_bridge_offline():
            try:
                subprocess.run(
                    [exe, "browser", "vs_ads", "open", url, "--window", "background"],
                    capture_output=True,
                    timeout=18,
                    check=False,
                )
                time.sleep(3.5)
                proc = subprocess.run(
                    [exe, "browser", "vs_ads", "eval", "document.documentElement.outerHTML"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=18,
                    check=False,
                )
                return proc.stdout or "", []
            except Exception as exc:
                self.last_diagnostic = f"Meta Ad Library 采集异常: {exc}"
            finally:
                subprocess.run([exe, "browser", "vs_ads", "close"], capture_output=True, timeout=8, check=False)
        return "", []

    @classmethod
    def parse_meta_relay_payload(
        cls,
        raw_text: str,
        limit: int = 8,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]:
        """Extract structured ad cards from Meta Ad Library SSR Relay JSON or GraphQL response text."""
        if not raw_text:
            return []
        now_ts = int(datetime.now(timezone.utc).timestamp())
        candidates: list[RawVideoCandidate] = []
        seen_ids: set[str] = set()

        for m in re.finditer(r'"ad_archive_id"\s*:\s*"(\d{8,})"', raw_text):
            ad_id = m.group(1)
            if ad_id in seen_ids:
                continue
            seen_ids.add(ad_id)

            window = raw_text[max(0, m.start() - 800) : min(len(raw_text), m.end() + 4800)]
            page_name_m = re.search(r'"page_name"\s*:\s*"([^"]+)"', window)
            page_id_m = re.search(r'"page_id"\s*:\s*"(\d+)"', window)
            start_m = re.search(r'"start_date"\s*:\s*(\d{9,11})', window)
            collation_m = re.search(r'"collation_count"\s*:\s*(\d+)', window)
            link_m = re.search(r'"link_url"\s*:\s*"([^"]+)"', window)
            body_m = re.search(r'"text"\s*:\s*"([^"]{8,400})"', window)
            vid_m = re.search(r'"video_hd_url"\s*:\s*"(https:[^"]+)"', window) or re.search(
                r'"video_sd_url"\s*:\s*"(https:[^"]+)"', window
            )

            page_name = cls._unescape_json_str(page_name_m.group(1)) if page_name_m else "Meta Advertiser"
            page_id = page_id_m.group(1) if page_id_m else page_name
            body_txt = cls._unescape_json_str(body_m.group(1)) if body_m else f"{page_name} Video Ad #{ad_id}"
            landing_url = cls._unescape_json_str(link_m.group(1)) if link_m else None
            direct_mp4 = cls._unescape_json_str(vid_m.group(1)) if vid_m else None

            active_days = 7
            pub_dt = None
            if start_m:
                st_ts = int(start_m.group(1))
                active_days = max(1, (now_ts - st_ts) // 86400)
                pub_dt = datetime.fromtimestamp(st_ts, tz=timezone.utc)

            variants = int(collation_m.group(1)) if collation_m else 1

            candidates.append(
                RawVideoCandidate(
                    platform="meta_ad_library",
                    platform_video_id=ad_id,
                    source_url=f"https://www.facebook.com/ads/library/?id={ad_id}",
                    download_url=direct_mp4,
                    landing_page_url=landing_url,
                    title=body_txt[:180],
                    description=body_txt,
                    creator_id=page_id,
                    creator_name=page_name,
                    creator_profile_url=f"https://www.facebook.com/{page_id}",
                    traffic_type="paid_ad",
                    seed_category=seed_category,
                    active_ad_days=active_days,
                    ad_variant_count=variants,
                    published_at=pub_dt,
                )
            )
            if len(candidates) >= limit:
                break

        return candidates

    @staticmethod
    def _unescape_json_str(s: str) -> str:
        try:
            return json.loads(f'"{s}"')
        except Exception:
            return s.replace("\\/", "/")


class TikTokTopAdsConnector:
    """TikTok Creative Center Top Ads public inspiration connector (SSR + Playwright XHR/<video> capture)."""

    name = "tiktok_top_ads"

    def __init__(self, region: str = "US") -> None:
        self.region = region.upper()
        self.last_diagnostic: Optional[str] = None

    def discover(
        self,
        query: str,
        limit: int = 8,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]:
        cc_url = (
            f"https://ads.tiktok.com/business/creativecenter/inspiration/topads/pc/en"
            f"?region={self.region}&keyword={quote(query)}"
        )
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        }
        proxy = settings.get_outbound_proxy(cc_url)
        raw_html = ""
        captured_mp4s: list[str] = []

        try:
            anti_crawl_guard.acquire("tiktok.com")
            with httpx.Client(timeout=18.0, follow_redirects=True, headers=headers, proxy=proxy) as client:
                r = client.get(cc_url)
                if r.status_code == 200:
                    raw_html = r.text
        except AntiCrawlCircuitOpenError as exc:
            self.last_diagnostic = str(exc)
            return []
        except Exception:
            pass

        cands = self.parse_creative_center_payload(raw_html, limit=limit, seed_category=seed_category)
        if not cands:
            try:
                raw_html, captured_mp4s = capture_page_html_and_streams_via_playwright(
                    cc_url, domain_key="tiktok.com", wait_ms=4500
                )
                cands = self.parse_creative_center_payload(raw_html, limit=limit, seed_category=seed_category)
                for idx, c in enumerate(cands):
                    if not c.download_url and idx < len(captured_mp4s):
                        c.download_url = captured_mp4s[idx]
            except AntiCrawlCircuitOpenError as exc:
                self.last_diagnostic = str(exc)
                return []

        return cands

    @classmethod
    def parse_creative_center_payload(
        cls,
        raw_html: str,
        limit: int = 8,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]:
        if not raw_html:
            return []
        materials: list[dict[str, Any]] = []
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', raw_html, re.S)
        if m:
            try:
                materials = cls._find_materials_list(json.loads(m.group(1)))
            except Exception:
                pass

        # Also scan intercepted XHR JSON chunks for `materials` array
        if not materials:
            for xm in re.finditer(r'\{"code"\s*:\s*0[^{]*?"materials"\s*:\s*\[.*?\}\s*\}', raw_html, re.S):
                try:
                    materials = cls._find_materials_list(json.loads(xm.group(0)))
                    if materials:
                        break
                except Exception:
                    continue

        out: list[RawVideoCandidate] = []
        for item in materials[:limit]:
            mat_id = str(item.get("id") or item.get("material_id") or "")
            if not mat_id:
                continue
            brand = str(item.get("brand_name") or "TikTok Advertiser").strip()
            title = str(item.get("ad_title") or f"{brand} Top Ad #{mat_id}").strip()
            likes = parse_compact_count(item.get("like"))
            ctr = item.get("ctr")
            v_info = item.get("video_info") or {}
            v_urls = v_info.get("video_url") or {}
            mp4_url = v_urls.get("720p") or v_urls.get("540p") or v_info.get("url")
            dur = float(v_info["duration"]) if v_info.get("duration") else None
            landing = str(item.get("landing_page") or "").strip() or None

            out.append(
                RawVideoCandidate(
                    platform="tiktok_creative_center",
                    platform_video_id=mat_id,
                    source_url=f"https://ads.tiktok.com/business/creativecenter/topads/{mat_id}/pc/en",
                    download_url=str(mp4_url) if mp4_url else None,
                    landing_page_url=landing,
                    title=title[:200],
                    description=title,
                    creator_id=brand.lower().replace(" ", "_"),
                    creator_name=brand,
                    duration_sec=dur,
                    traffic_type="paid_ad",
                    seed_category=seed_category,
                    likes=likes,
                    active_ad_days=18,
                    platform_cvr_tier=f"TikTok Top Ads (CTR {ctr})" if ctr else "TikTok Top Ads Selected",
                )
            )
        return out

    @classmethod
    def _find_materials_list(cls, node: Any) -> list[dict[str, Any]]:
        if isinstance(node, dict):
            for k in ("materials", "material_list", "list"):
                val = node.get(k)
                if isinstance(val, list) and val and isinstance(val[0], dict) and (
                    "ad_title" in val[0] or "brand_name" in val[0] or "video_info" in val[0]
                ):
                    return val
            for v in node.values():
                found = cls._find_materials_list(v)
                if found:
                    return found
        elif isinstance(node, list):
            for elem in node:
                found = cls._find_materials_list(elem)
                if found:
                    return found
        return []
