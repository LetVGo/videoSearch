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

from videosearch.schemas.domain import RawVideoCandidate


def parse_compact_count(val: Any) -> Optional[int]:
    """Parse Chinese/English compact metric strings like '12.5万', '1.3亿', '45.2K', '1.2M', '12,340' into int."""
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


def find_opencli_executable() -> Optional[str]:
    found = shutil.which("opencli") or shutil.which("opencli.cmd")
    if found:
        return found
    win_npm = Path.home() / "AppData" / "Roaming" / "npm" / "opencli.CMD"
    return str(win_npm) if win_npm.is_file() else None


def run_opencli_command(args: list[str], timeout_sec: int = 35) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Invoke local OpenCLI adapter (`-f json`) and return `(rows, diagnostic_error)`."""
    exe = find_opencli_executable()
    if not exe:
        return [], "未检测到本机 opencli，请安装 @jackwener/opencli 并启用 Chrome 扩展"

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
        return [], "opencli 调用超时：请确认桌面 Chrome 已打开且 OpenCLI Browser Bridge 已连接"
    except Exception as exc:
        return [], f"opencli 调用异常: {exc}"

    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    if "AUTH_REQUIRED" in combined or "not logged in" in combined.lower():
        return [], "需要登录态 (AUTH_REQUIRED)：请先在桌面 Chrome 浏览器中登录对应平台一次，OpenCLI 将自动复用会话"
    if "extension" in combined.lower() and "connect" in combined.lower() and proc.returncode != 0:
        return [], "OpenCLI 尚未连接到 Chrome 扩展：请保持 Chrome 打开状态后重试"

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
    """Zero-reverse-engineering connector for Douyin, Xiaohongshu, and TikTok via local OpenCLI browser session."""

    def __init__(self, platform: str = "douyin") -> None:
        self.platform = platform.lower()  # douyin | xiaohongshu | tiktok
        self.name = f"opencli_{self.platform}"
        self.last_diagnostic: Optional[str] = None

    def discover(
        self,
        query: str,
        limit: int = 10,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]:
        if self.platform not in ("douyin", "xiaohongshu", "tiktok"):
            raise ValueError(f"Unsupported OpenCLI social platform: {self.platform}")

        rows, err = run_opencli_command(
            [self.platform, "search", query, "--limit", str(limit), "--window", "background"],
            timeout_sec=40,
        )
        self.last_diagnostic = err
        if not rows:
            return []

        candidates: list[RawVideoCandidate] = []
        for idx, row in enumerate(rows[:limit], start=1):
            cand = self._map_row(row, idx, seed_category=seed_category)
            if cand:
                # For Xiaohongshu top hits, optionally enrich full note body via xsec_token URL (per agent-reach spec)
                if self.platform == "xiaohongshu" and len(candidates) < 4 and "xsec_token=" in cand.source_url:
                    self._enrich_xhs_note_in_place(cand)
                    time.sleep(1.5)  # Respect agent-reach 2s anti-rate-limit guidance
                candidates.append(cand)
        return candidates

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

    def _enrich_xhs_note_in_place(self, cand: RawVideoCandidate) -> None:
        detail_rows, _ = run_opencli_command(
            ["xiaohongshu", "note", cand.source_url, "--window", "background"],
            timeout_sec=25,
        )
        if not detail_rows:
            return
        d = detail_rows[0]
        body = str(d.get("content") or d.get("desc") or "").strip()
        if body:
            cand.description = body
        favs = parse_compact_count(d.get("collected_count") or d.get("favorites") or d.get("collects"))
        if favs is not None:
            cand.favorites = favs
        comms = parse_compact_count(d.get("comment_count") or d.get("comments"))
        if comms is not None:
            cand.comments = comms
        uid = str(d.get("user_id") or d.get("author_id") or "").strip()
        if uid:
            cand.creator_id = uid
            cand.creator_profile_url = f"https://www.xiaohongshu.com/user/profile/{uid}"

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
    """Public Meta Ad Library video creative connector (parses active longevity days, collation variants & landing URLs)."""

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
        html_or_json = self._fetch_page_payload(ad_lib_url)
        if not html_or_json:
            return []
        return self.parse_meta_relay_payload(html_or_json, limit=limit, seed_category=seed_category)

    def _fetch_page_payload(self, url: str) -> str:
        # 1) Try direct public HTTP GET first
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True, headers=headers) as client:
                r = client.get(url)
                if r.status_code == 200 and "ad_archive_id" in r.text:
                    return r.text
        except Exception:
            pass

        # 2) Fallback: read live rendered DOM/HTML via OpenCLI browser bridge if Chrome is running
        exe = find_opencli_executable()
        if exe:
            try:
                subprocess.run([exe, "browser", "open", url], capture_output=True, timeout=20, check=False)
                time.sleep(3.5)
                proc = subprocess.run(
                    [exe, "browser", "eval", "document.documentElement.outerHTML"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=20,
                    check=False,
                )
                if proc.stdout:
                    return proc.stdout
            except Exception as exc:
                self.last_diagnostic = f"Meta Ad Library 浏览器桥接读取失败: {exc}"
        return ""

    @classmethod
    def parse_meta_relay_payload(
        cls,
        raw_text: str,
        limit: int = 8,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]:
        """Extract structured ad cards from Meta Ad Library SSR Relay JSON or DOM text."""
        now_ts = int(datetime.now(timezone.utc).timestamp())
        candidates: list[RawVideoCandidate] = []
        seen_ids: set[str] = set()

        # Match `"ad_archive_id":"12345"` blocks inside Meta's SSR JSON script payloads
        for m in re.finditer(r'"ad_archive_id"\s*:\s*"(\d{8,})"', raw_text):
            ad_id = m.group(1)
            if ad_id in seen_ids:
                continue
            seen_ids.add(ad_id)

            window = raw_text[max(0, m.start() - 600) : min(len(raw_text), m.end() + 3600)]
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
                    direct_media_url=direct_mp4,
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
    """TikTok Creative Center Top Ads public inspiration connector."""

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
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
            ),
        }
        raw_html = ""
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True, headers=headers) as client:
                r = client.get(cc_url)
                if r.status_code == 200:
                    raw_html = r.text
        except Exception:
            pass

        if "material_list" not in raw_html:
            exe = find_opencli_executable()
            if exe:
                try:
                    subprocess.run([exe, "browser", "open", cc_url], capture_output=True, timeout=20, check=False)
                    time.sleep(3.5)
                    proc = subprocess.run(
                        [exe, "browser", "eval", "document.documentElement.outerHTML"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=20,
                        check=False,
                    )
                    raw_html = proc.stdout or raw_html
                except Exception as exc:
                    self.last_diagnostic = f"TikTok Creative Center 浏览器桥接异常: {exc}"

        return self.parse_creative_center_payload(raw_html, limit=limit, seed_category=seed_category)

    @classmethod
    def parse_creative_center_payload(
        cls,
        raw_html: str,
        limit: int = 8,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]:
        if not raw_html:
            return []
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', raw_html, re.S)
        if not m:
            return []
        try:
            next_data = json.loads(m.group(1))
        except Exception:
            return []

        materials = cls._find_materials_list(next_data)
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
                    direct_media_url=str(mp4_url) if mp4_url else None,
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
