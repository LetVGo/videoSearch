from __future__ import annotations

import hashlib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx

from videosearch.config import settings

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    )
}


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


def download_video(
    url: str,
    dedup_key: str,
    referer: Optional[str] = None,
    prefer_direct_http: bool = False,
) -> Optional[DownloadResult]:
    """Download video to data/media/videos/<safe_key>.mp4 via yt-dlp or direct HTTP."""
    stem = _safe_stem(dedup_key)
    target_path = settings.videos_dir / f"{stem}.mp4"

    if target_path.is_file() and target_path.stat().st_size > 10_000:
        return DownloadResult(
            local_path=target_path,
            rel_path=target_path.relative_to(settings.resolved_data_dir).as_posix(),
            sha256=compute_sha256(target_path),
            size_bytes=target_path.stat().st_size,
        )

    # Native Bilibili direct MP4 stream resolver (bypasses yt-dlp 403/412风控)
    bili_match = re.search(r"bilibili\.com/video/(BV[A-Za-z0-9]+)", url)
    if bili_match:
        bvid = bili_match.group(1)
        if _download_bilibili_mp4(bvid, target_path) and target_path.is_file() and target_path.stat().st_size > 10_000:
            return DownloadResult(
                local_path=target_path,
                rel_path=target_path.relative_to(settings.resolved_data_dir).as_posix(),
                sha256=compute_sha256(target_path),
                size_bytes=target_path.stat().st_size,
            )

    is_direct_media = prefer_direct_http or any(
        url.lower().split("?")[0].endswith(ext) for ext in (".mp4", ".mov", ".webm", ".m4v")
    )

    if is_direct_media:
        ok = _download_direct_http(url, target_path, referer=referer)
        if ok and target_path.is_file() and target_path.stat().st_size > 10_000:
            return DownloadResult(
                local_path=target_path,
                rel_path=target_path.relative_to(settings.resolved_data_dir).as_posix(),
                sha256=compute_sha256(target_path),
                size_bytes=target_path.stat().st_size,
            )

    ytdlp = settings.get_ytdlp()
    if ytdlp:
        ok = _download_via_ytdlp(ytdlp, url, target_path, referer=referer)
        if ok and target_path.is_file() and target_path.stat().st_size > 10_000:
            return DownloadResult(
                local_path=target_path,
                rel_path=target_path.relative_to(settings.resolved_data_dir).as_posix(),
                sha256=compute_sha256(target_path),
                size_bytes=target_path.stat().st_size,
            )

    # Last fallback: try direct HTTP anyway
    if not is_direct_media and _download_direct_http(url, target_path, referer=referer):
        if target_path.is_file() and target_path.stat().st_size > 10_000:
            return DownloadResult(
                local_path=target_path,
                rel_path=target_path.relative_to(settings.resolved_data_dir).as_posix(),
                sha256=compute_sha256(target_path),
                size_bytes=target_path.stat().st_size,
            )

    return None


def _download_bilibili_mp4(bvid: str, target_path: Path) -> bool:
    """Resolve progressive MP4 via Bilibili playurl API (`fnval=1`) and download with proper Referer."""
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


def _download_direct_http(url: str, target_path: Path, referer: Optional[str] = None) -> bool:
    headers = dict(DEFAULT_HEADERS)
    if referer:
        headers["Referer"] = referer
    tmp_path = target_path.with_suffix(".part")
    try:
        with httpx.Client(timeout=45.0, follow_redirects=True, headers=headers) as client:
            with client.stream("GET", url) as resp:
                ct = resp.headers.get("content-type", "").lower()
                if resp.status_code >= 400 or "text/html" in ct or "application/json" in ct:
                    return False
                with tmp_path.open("wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=262_144):
                        f.write(chunk)
        if tmp_path.stat().st_size > 10_000:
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
    ffmpeg_bin = settings.get_ffmpeg()
    if ffmpeg_bin:
        cmd.extend(["--ffmpeg-location", str(Path(ffmpeg_bin).parent)])
    # Only pass custom referer for raw CDN links, not sites with built-in yt-dlp extractors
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
            timeout=120,
            check=False,
        )
        if target_path.is_file() and target_path.stat().st_size > 10_000:
            return True
        # Check if yt-dlp produced another extension
        for ext in (".mkv", ".webm", ".mov"):
            alt = target_path.with_suffix(ext)
            if alt.is_file() and alt.stat().st_size > 10_000:
                alt.replace(target_path)
                return True
    except Exception:
        return False
    return False
