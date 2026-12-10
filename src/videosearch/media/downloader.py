from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx

from videosearch.core.config import settings
from videosearch.core.rate_limiter import anti_crawl_guard

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}

_DIRECT_STREAM_CDN_DOMAINS: tuple[str, ...] = (
    "xhscdn.com",
    "douyinvod.com",
    "bytevcloudcdn.com",
    "fbcdn.net",
    "tiktokcdn.com",
    "tiktokv.com",
    "hdslb.com",
    "bilivideo.com",
    "googlevideo.com",
)


@dataclass
class DownloadResult:
    local_path: Path
    rel_path: str
    sha256: str
    size_bytes: int


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_stem(dedup_key: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", dedup_key).strip("_")


def _looks_like_valid_video_binary(file_path: Path) -> bool:
    """Verify downloaded file exceeds 10KB and starts with a real media container signature (not HTML/JSON)."""
    if not file_path.is_file() or file_path.stat().st_size <= 10_000:
        return False
    head = file_path.read_bytes()[:64]
    low = head.lstrip().lower()
    if low.startswith((b"<!doctype", b"<html", b"{\"error", b"{\"code")):
        return False
    # MP4/MOV (`ftyp`), WebM/MKV (`\x1a\x45\xdf\xa3`), FLV (`FLV`), MPEG-TS (`G`)
    if b"ftyp" in head[:32] or head.startswith((b"\x1a\x45\xdf\xa3", b"FLV")):
        return True
    return True


def _infer_platform_referer(url: str, explicit_referer: Optional[str]) -> Optional[str]:
    if explicit_referer:
        return explicit_referer
    low = url.lower()
    if "xhscdn.com" in low or "xiaohongshu.com" in low:
        return "https://www.xiaohongshu.com/"
    if "douyinvod.com" in low or "bytevcloudcdn.com" in low or "douyin.com" in low:
        return "https://www.douyin.com/"
    if "tiktokcdn.com" in low or "tiktok.com" in low:
        return "https://www.tiktok.com/"
    if "fbcdn.net" in low or "facebook.com" in low:
        return "https://www.facebook.com/"
    return None


def _finalize_result(target_path: Path) -> Optional[DownloadResult]:
    if not _looks_like_valid_video_binary(target_path):
        return None
    return DownloadResult(
        local_path=target_path,
        rel_path=target_path.relative_to(settings.resolved_data_dir).as_posix(),
        sha256=compute_sha256(target_path),
        size_bytes=target_path.stat().st_size,
    )


def download_video(
    url: str,
    dedup_key: str,
    referer: Optional[str] = None,
    prefer_direct_http: bool = False,
) -> Optional[DownloadResult]:
    """Download video to `data/media/videos/<safe_key>.mp4` via platform stream resolver, direct CDN HTTP, or yt-dlp."""
    stem = _safe_stem(dedup_key)
    target_path = settings.videos_dir / f"{stem}.mp4"

    existing = _finalize_result(target_path)
    if existing:
        return existing

    low_url = url.lower()
    eff_referer = _infer_platform_referer(url, referer)

    # 1. Native Bilibili progressive MP4 stream resolver
    bili_match = re.search(r"bilibili\.com/video/(BV[A-Za-z0-9]+)", url)
    if bili_match:
        bvid = bili_match.group(1)
        if _download_bilibili_mp4(bvid, target_path):
            res = _finalize_result(target_path)
            if res:
                return res

    # 2. Xiaohongshu note URL -> resolve watermark-free xhscdn stream or OpenCLI download
    if ("xiaohongshu.com/" in low_url or "xhslink.com/" in low_url) and "xhscdn.com" not in low_url:
        if _download_xiaohongshu_mp4(url, target_path):
            res = _finalize_result(target_path)
            if res:
                return res

    # 3. Douyin share/video URL -> resolve watermark-free play_addr stream
    if ("douyin.com/" in low_url or "iesdouyin.com/" in low_url) and "douyinvod.com" not in low_url:
        if _download_douyin_mp4(url, target_path):
            res = _finalize_result(target_path)
            if res:
                return res

    # 4. Direct CDN media URL (xhscdn / douyinvod / fbcdn / .mp4)
    is_direct_media = (
        prefer_direct_http
        or any(low_url.split("?")[0].endswith(ext) for ext in (".mp4", ".mov", ".webm", ".m4v"))
        or any(cdn in low_url for cdn in _DIRECT_STREAM_CDN_DOMAINS)
    )
    if is_direct_media:
        if _download_direct_http(url, target_path, referer=eff_referer):
            res = _finalize_result(target_path)
            if res:
                return res

    # 5. Universal yt-dlp with Node JS runtime & automatic split-tunnel proxy (YouTube / TikTok / Twitter / etc.)
    ytdlp = settings.get_ytdlp()
    if ytdlp:
        if _download_via_ytdlp(ytdlp, url, target_path, referer=eff_referer):
            res = _finalize_result(target_path)
            if res:
                return res

    # 6. Final direct HTTP fallback
    if not is_direct_media and _download_direct_http(url, target_path, referer=eff_referer):
        res = _finalize_result(target_path)
        if res:
            return res

    return None


def _download_bilibili_mp4(bvid: str, target_path: Path) -> bool:
    """Resolve progressive MP4 via Bilibili playurl API (`fnval=1`) and download with proper Referer."""
    anti_crawl_guard.acquire("bilibili.com")
    headers = {
        **DEFAULT_HEADERS,
        "Referer": f"https://www.bilibili.com/video/{bvid}",
    }
    try:
        with httpx.Client(timeout=30.0, follow_redirects=True, headers=headers) as client:
            client.get("https://www.bilibili.com/")
            v_resp = client.get("https://api.bilibili.com/x/web-interface/view", params={"bvid": bvid})
            cid = ((v_resp.json().get("data") or {}) if v_resp.status_code == 200 else {}).get("cid")
            if not cid:
                return False
            p_resp = client.get(
                "https://api.bilibili.com/x/player/playurl",
                params={"bvid": bvid, "cid": cid, "qn": 64, "fnval": 1},
            )
            durls = ((p_resp.json().get("data") or {}) if p_resp.status_code == 200 else {}).get("durl") or []
            mp4_url = durls[0].get("url") if durls else None
            if not mp4_url:
                return False
        return _download_direct_http(mp4_url, target_path, referer=f"https://www.bilibili.com/video/{bvid}")
    except Exception:
        return False


def _download_xiaohongshu_mp4(note_url: str, target_path: Path) -> bool:
    from videosearch.connectors.opencli_and_ads import is_opencli_bridge_offline, find_opencli_executable
    from videosearch.connectors.stream_resolvers import resolve_xiaohongshu_url

    # Route A: Self-owned SSR __INITIAL_STATE__ / Playwright stream resolver
    try:
        cand = resolve_xiaohongshu_url(note_url)
        if cand and cand.download_url:
            if _download_direct_http(cand.download_url, target_path, referer="https://www.xiaohongshu.com/"):
                return True
    except Exception:
        pass

    # Route B: Official `opencli xiaohongshu download` when Chrome Bridge is active
    exe = find_opencli_executable()
    if exe and not is_opencli_bridge_offline():
        tmp_dir = settings.videos_dir / f"_xhs_tmp_{target_path.stem}"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(
                [exe, "xiaohongshu", "download", note_url, "--output", str(tmp_dir), "--window", "background"],
                capture_output=True,
                timeout=35,
                check=False,
            )
            mp4s = sorted(tmp_dir.rglob("*.mp4"), key=lambda p: p.stat().st_size, reverse=True)
            if mp4s and mp4s[0].stat().st_size > 10_000:
                mp4s[0].replace(target_path)
                return True
        except Exception:
            pass
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    return False


def _download_douyin_mp4(video_url: str, target_path: Path) -> bool:
    from videosearch.connectors.stream_resolvers import resolve_douyin_or_tiktok_url

    try:
        cand = resolve_douyin_or_tiktok_url(video_url)
        if cand and cand.download_url:
            return _download_direct_http(cand.download_url, target_path, referer="https://www.douyin.com/")
    except Exception:
        pass
    return False


def _download_direct_http(url: str, target_path: Path, referer: Optional[str] = None) -> bool:
    headers = dict(DEFAULT_HEADERS)
    if referer:
        headers["Referer"] = referer
    proxy = settings.get_outbound_proxy(url)
    tmp_path = target_path.with_suffix(".part")
    try:
        with httpx.Client(timeout=60.0, follow_redirects=True, headers=headers, proxy=proxy) as client:
            with client.stream("GET", url) as resp:
                ct = resp.headers.get("content-type", "").lower()
                if resp.status_code >= 400 or "text/html" in ct or "application/json" in ct:
                    return False
                with tmp_path.open("wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=262_144):
                        f.write(chunk)
        if _looks_like_valid_video_binary(tmp_path):
            tmp_path.replace(target_path)
            return True
    except Exception:
        pass
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return False


def _download_via_ytdlp(
    ytdlp_bin: str,
    url: str,
    target_path: Path,
    referer: Optional[str] = None,
) -> bool:
    cmd = [
        ytdlp_bin,
        "--no-playlist",
        "--no-warnings",
        "--no-update",
        "--js-runtimes",
        "node",
        "-f",
        "bv*[vcodec^=avc1][height<=720]+ba/bv*[height<=720]+ba/b",
        "--merge-output-format",
        "mp4",
        "-o",
        str(target_path),
    ]
    proxy = settings.get_outbound_proxy(url)
    if proxy:
        cmd.extend(["--proxy", proxy])

    ffmpeg_bin = settings.get_ffmpeg()
    if ffmpeg_bin:
        cmd.extend(["--ffmpeg-location", str(Path(ffmpeg_bin).parent)])
    if referer and not any(d in url.lower() for d in ("bilibili.com", "youtube.com", "youtu.be", "tiktok.com")):
        cmd.extend(["--referer", referer])

    cmd.append(url)
    try:
        subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=150,
            check=False,
        )
        if _looks_like_valid_video_binary(target_path):
            return True
        for ext in (".mkv", ".webm", ".mov"):
            alt = target_path.with_suffix(ext)
            if _looks_like_valid_video_binary(alt):
                alt.replace(target_path)
                return True
    except Exception:
        return False
    return False
