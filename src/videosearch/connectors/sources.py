from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

import httpx

from videosearch.core.config import settings
from videosearch.core.rate_limiter import anti_crawl_guard
from videosearch.schemas.domain import RawVideoCandidate


class BaseConnector(Protocol):
    name: str

    def discover(
        self,
        query: str,
        limit: int = 10,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]: ...


def extract_urls_from_text(text: Optional[str]) -> list[str]:
    if not text:
        return []
    matches = re.findall(r"https?://[^\s<>\"'）)】\]]+", text)
    cleaned: list[str] = []
    for m in matches:
        u = m.rstrip(".,;:!?")
        if u not in cleaned:
            cleaned.append(u)
    return cleaned


class YtDlpUniversalConnector:
    """Connector for YouTube / Shorts (`ytsearch` + optional free YouTube Data API v3), TikTok, and direct URLs."""

    name = "ytdlp_universal"

    def discover(
        self,
        query: str,
        limit: int = 8,
        seed_category: Optional[str] = None,
        search_engine: str = "ytsearch",  # ytsearch | bilisearch
    ) -> list[RawVideoCandidate]:
        is_url = query.startswith(("http://", "https://"))
        target_domain = query if is_url else ("https://www.bilibili.com" if search_engine == "bilisearch" else "https://www.youtube.com")
        anti_crawl_guard.acquire(target_domain)

        # Optional Free Route: Official YouTube Data API v3 (10,000 free quota/day) when key configured
        if not is_url and search_engine == "ytsearch" and settings.youtube_api_key:
            api_hits = self._discover_via_youtube_data_api_v3(query, limit=limit, seed_category=seed_category)
            if api_hits:
                anti_crawl_guard.report_success("youtube.com")
                return api_hits

        ytdlp = settings.get_ytdlp()
        if not ytdlp:
            return []

        fetch_n = 1 if is_url else min(20, max(limit * 2, limit + 4))
        expr = query if is_url else f"{search_engine}{fetch_n}:{query}"
        cmd = [
            ytdlp,
            "--dump-json",
            "--no-warnings",
            "--no-update",
            "--skip-download",
            "--no-playlist",
            "--js-runtimes",
            "node",
        ]
        proxy = settings.get_outbound_proxy(target_domain)
        if proxy:
            cmd.extend(["--proxy", proxy])
        cmd.append(expr)

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                check=False,
            )
        except Exception:
            return []

        short_items: list[RawVideoCandidate] = []
        long_items: list[RawVideoCandidate] = []
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                info = json.loads(line)
            except Exception:
                continue
            cand = self._map_ytdlp_info(info, seed_category=seed_category)
            if not cand:
                continue
            if is_url or not cand.duration_sec or cand.duration_sec <= 300.0:
                short_items.append(cand)
            elif cand.duration_sec <= 720.0:
                long_items.append(cand)
        items = (short_items + long_items)[:limit]
        if items:
            anti_crawl_guard.report_success(target_domain)
        return items

    def _discover_via_youtube_data_api_v3(
        self,
        query: str,
        limit: int = 8,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]:
        proxy = settings.get_outbound_proxy("https://www.googleapis.com")
        try:
            with httpx.Client(timeout=15.0, proxy=proxy) as client:
                s_resp = client.get(
                    "https://www.googleapis.com/youtube/v3/search",
                    params={
                        "part": "snippet",
                        "q": query,
                        "type": "video",
                        "videoDuration": "short",
                        "order": "viewCount",
                        "maxResults": min(25, limit * 2),
                        "key": settings.youtube_api_key,
                    },
                )
                if s_resp.status_code != 200:
                    return []
                search_items = s_resp.json().get("items") or []
                vid_ids = [
                    str((it.get("id") or {}).get("videoId") or "")
                    for it in search_items
                    if (it.get("id") or {}).get("videoId")
                ]
                if not vid_ids:
                    return []
                v_resp = client.get(
                    "https://www.googleapis.com/youtube/v3/videos",
                    params={
                        "part": "snippet,statistics,contentDetails",
                        "id": ",".join(vid_ids[:limit]),
                        "key": settings.youtube_api_key,
                    },
                )
                if v_resp.status_code != 200:
                    return []
                out: list[RawVideoCandidate] = []
                for v in v_resp.json().get("items") or []:
                    vid = str(v.get("id") or "")
                    snip = v.get("snippet") or {}
                    st = v.get("statistics") or {}
                    desc = str(snip.get("description") or "").strip() or None
                    ext_urls = [
                        u for u in extract_urls_from_text(desc) if "youtube.com" not in u.lower()
                    ]
                    ch_id = str(snip.get("channelId") or "unknown")
                    out.append(
                        RawVideoCandidate(
                            platform="youtube",
                            platform_video_id=vid,
                            source_url=f"https://www.youtube.com/watch?v={vid}",
                            landing_page_url=ext_urls[0] if ext_urls else None,
                            title=str(snip.get("title") or "").strip(),
                            description=desc,
                            creator_id=ch_id,
                            creator_name=str(snip.get("channelTitle") or "YouTube Creator"),
                            creator_profile_url=f"https://www.youtube.com/channel/{ch_id}",
                            traffic_type="native_spark_ad" if ext_urls else "organic_viral",
                            seed_category=seed_category,
                            views=_int_or_none(st.get("viewCount")),
                            likes=_int_or_none(st.get("likeCount")),
                            comments=_int_or_none(st.get("commentCount")),
                        )
                    )
                return out
        except Exception:
            return []

    def fetch_single_url(
        self,
        url: str,
        seed_category: Optional[str] = None,
    ) -> Optional[RawVideoCandidate]:
        found = self.discover(url, limit=1, seed_category=seed_category)
        return found[0] if found else None

    def _map_ytdlp_info(
        self,
        info: dict[str, Any],
        seed_category: Optional[str] = None,
    ) -> Optional[RawVideoCandidate]:
        vid_id = str(info.get("id") or "").strip()
        web_url = str(info.get("webpage_url") or info.get("original_url") or info.get("url") or "").strip()
        if not vid_id or not web_url:
            return None

        extractor = str(info.get("extractor_key") or info.get("extractor") or "web").lower()
        if "bili" in extractor:
            platform = "bilibili"
        elif "youtube" in extractor:
            platform = "youtube"
        elif "tiktok" in extractor:
            platform = "tiktok"
        elif "douyin" in extractor:
            platform = "douyin"
        else:
            platform = re.sub(r"[^a-z0-9]+", "_", extractor).strip("_") or "web"

        desc = str(info.get("description") or "").strip() or None
        ext_urls = [
            u
            for u in extract_urls_from_text(desc)
            if not any(d in u.lower() for d in ("bilibili.com/video", "youtube.com/watch", "tiktok.com/@"))
        ]

        pub_dt: Optional[datetime] = None
        if info.get("timestamp"):
            try:
                pub_dt = datetime.fromtimestamp(float(info["timestamp"]), tz=timezone.utc)
            except Exception:
                pass
        elif info.get("upload_date") and len(str(info["upload_date"])) == 8:
            try:
                pub_dt = datetime.strptime(str(info["upload_date"]), "%Y%m%d").replace(tzinfo=timezone.utc)
            except Exception:
                pass

        uploader_id = str(info.get("uploader_id") or info.get("channel_id") or "unknown")
        profile_url = info.get("uploader_url") or info.get("channel_url")
        if not profile_url and platform == "bilibili" and uploader_id.isdigit():
            profile_url = f"https://space.bilibili.com/{uploader_id}"

        return RawVideoCandidate(
            platform=platform,
            platform_video_id=vid_id,
            source_url=web_url,
            landing_page_url=ext_urls[0] if ext_urls else None,
            title=str(info.get("title") or "").strip(),
            description=desc,
            duration_sec=float(info["duration"]) if info.get("duration") else None,
            cover_image_url=str(info.get("thumbnail") or "") or None,
            creator_id=uploader_id,
            creator_name=str(info.get("uploader") or info.get("channel") or "Unknown"),
            creator_profile_url=str(profile_url) if profile_url else None,
            follower_count=int(info["channel_follower_count"]) if info.get("channel_follower_count") else None,
            traffic_type="native_spark_ad" if ext_urls else "organic_viral",
            seed_category=seed_category,
            views=int(info["view_count"]) if info.get("view_count") is not None else None,
            likes=int(info["like_count"]) if info.get("like_count") is not None else None,
            favorites=int(info["favorite_count"]) if info.get("favorite_count") is not None else None,
            comments=int(info["comment_count"]) if info.get("comment_count") is not None else None,
            shares=int(info["repost_count"]) if info.get("repost_count") is not None else None,
            bgm_title=str(info.get("track") or "") or None,
            published_at=pub_dt,
        )


class BilibiliPublicConnector:
    """Fast zero-login Bilibili public API connector (returns exact views, likes, favorites, author space URL, and pinned/desc links)."""

    name = "bilibili_public"

    def discover(
        self,
        query: str,
        limit: int = 10,
        seed_category: Optional[str] = None,
    ) -> list[RawVideoCandidate]:
        anti_crawl_guard.acquire("bilibili.com")
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Referer": "https://www.bilibili.com/",
        }
        candidates: list[RawVideoCandidate] = []
        try:
            with httpx.Client(timeout=18.0, follow_redirects=True, headers=headers) as client:
                client.get("https://www.bilibili.com/")
                raw_list: list[dict[str, Any]] = []

                resp_top = client.get(
                    "https://api.bilibili.com/x/web-interface/search/type",
                    params={
                        "search_type": "video",
                        "keyword": query,
                        "order": "click",
                        "duration": 1,
                        "page": 1,
                    },
                )
                if resp_top.status_code == 200 and resp_top.json().get("code") == 0:
                    top_data = resp_top.json().get("data") or {}
                    raw_list.extend(top_data.get("result") or [])

                resp = client.get(
                    "https://api.bilibili.com/x/web-interface/search/all/v2",
                    params={
                        "keyword": query,
                        "page": 1,
                    },
                )
                if resp.status_code == 200 and resp.json().get("code") == 0:
                    data = resp.json().get("data") or {}
                    for block in data.get("result") or []:
                        if isinstance(block, dict) and block.get("result_type") == "video":
                            raw_list.extend(block.get("data") or [])

                if not raw_list:
                    return []

                dedup: dict[str, dict[str, Any]] = {}
                for r in raw_list:
                    bv = str(r.get("bvid") or "").strip()
                    if bv and bv not in dedup:
                        dedup[bv] = r
                raw_list = sorted(dedup.values(), key=lambda x: int(x.get("play") or 0), reverse=True)

                for item in raw_list[: limit * 3]:
                    bvid = str(item.get("bvid") or "").strip()
                    if not bvid:
                        continue
                    est_dur = _parse_bili_duration(str(item.get("duration") or ""))
                    if est_dur and est_dur > 420.0:
                        continue
                    cand = self._enrich_bvid_detail(client, bvid, item, seed_category=seed_category)
                    if cand and (not cand.duration_sec or cand.duration_sec <= 420.0):
                        candidates.append(cand)
                    if len(candidates) >= limit:
                        break
                if candidates:
                    anti_crawl_guard.report_success("bilibili.com")
        except Exception:
            pass

        if not candidates:
            return YtDlpUniversalConnector().discover(
                query, limit=limit, seed_category=seed_category, search_engine="bilisearch"
            )
        return candidates

    def _enrich_bvid_detail(
        self,
        client: httpx.Client,
        bvid: str,
        search_item: dict[str, Any],
        seed_category: Optional[str] = None,
    ) -> Optional[RawVideoCandidate]:
        try:
            if not client.cookies:
                client.get("https://www.bilibili.com/")
            v_resp = client.get(
                "https://api.bilibili.com/x/web-interface/view",
                params={"bvid": bvid},
            )
            v_data = (v_resp.json().get("data") or {}) if v_resp.status_code == 200 else {}
        except Exception:
            v_data = {}

        title_raw = str(v_data.get("title") or search_item.get("title") or "")
        title = re.sub(r"<[^>]+>", "", title_raw).strip()
        desc = str(v_data.get("desc") or search_item.get("description") or "").strip() or None
        stat = v_data.get("stat") or {}
        owner = v_data.get("owner") or {}

        mid = str(owner.get("mid") or search_item.get("mid") or "unknown")
        author = str(owner.get("name") or search_item.get("author") or "Unknown")

        followers: Optional[int] = None
        if mid.isdigit():
            try:
                c_resp = client.get(
                    "https://api.bilibili.com/x/web-interface/card",
                    params={"mid": mid},
                )
                if c_resp.status_code == 200:
                    card_data = c_resp.json().get("data") or {}
                    followers = int(card_data.get("follower") or 0) or None
            except Exception:
                pass

        dur_sec = float(v_data.get("duration") or 0.0) or _parse_bili_duration(str(search_item.get("duration") or ""))
        pub_ts = v_data.get("pubdate") or search_item.get("pubdate")
        pub_dt = (
            datetime.fromtimestamp(float(pub_ts), tz=timezone.utc)
            if pub_ts
            else None
        )
        pic = str(v_data.get("pic") or search_item.get("pic") or "")
        if pic.startswith("//"):
            pic = "https:" + pic

        ext_urls = extract_urls_from_text(desc)
        return RawVideoCandidate(
            platform="bilibili",
            platform_video_id=bvid,
            source_url=f"https://www.bilibili.com/video/{bvid}",
            landing_page_url=ext_urls[0] if ext_urls else None,
            title=title,
            description=desc,
            duration_sec=dur_sec,
            cover_image_url=pic or None,
            creator_id=mid,
            creator_name=author,
            creator_profile_url=f"https://space.bilibili.com/{mid}" if mid.isdigit() else None,
            creator_avatar_url=str(owner.get("face") or "") or None,
            follower_count=followers,
            traffic_type="native_spark_ad" if ext_urls else "organic_viral",
            seed_category=seed_category,
            views=int(stat["view"]) if stat.get("view") is not None else _int_or_none(search_item.get("play")),
            likes=int(stat["like"]) if stat.get("like") is not None else _int_or_none(search_item.get("like")),
            favorites=int(stat["favorite"]) if stat.get("favorite") is not None else _int_or_none(search_item.get("favorites")),
            comments=int(stat["reply"]) if stat.get("reply") is not None else _int_or_none(search_item.get("review")),
            shares=int(stat["share"]) if stat.get("share") is not None else None,
            published_at=pub_dt,
        )


def load_candidates_from_json_file(file_path: Path) -> list[RawVideoCandidate]:
    """Import ad/viral candidates from a JSON or JSONL batch file (Meta Ads, TikTok Top Ads, CSV export, etc.)."""
    raw_text = file_path.read_text(encoding="utf-8")
    if file_path.suffix.lower() == ".jsonl":
        records = [json.loads(line) for line in raw_text.splitlines() if line.strip()]
    else:
        parsed = json.loads(raw_text)
        records = parsed if isinstance(parsed, list) else (parsed.get("items") or parsed.get("records") or [])
    return [RawVideoCandidate.model_validate(r) for r in records]


def _parse_bili_duration(dur_str: str) -> Optional[float]:
    if not dur_str or ":" not in dur_str:
        return None
    parts = dur_str.strip().split(":")
    try:
        if len(parts) == 2:
            return float(int(parts[0]) * 60 + int(parts[1]))
        if len(parts) == 3:
            return float(int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]))
    except ValueError:
        return None
    return None


def _int_or_none(val: Any) -> Optional[int]:
    if val is None:
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None
