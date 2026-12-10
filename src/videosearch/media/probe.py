from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from videosearch.config import settings


@dataclass
class VideoProbeMeta:
    duration_sec: float
    width: int
    height: int
    fps: float
    has_audio: bool
    aigc_metadata_tag: Optional[str] = None

    @property
    def resolution(self) -> str:
        if self.width and self.height:
            return f"{self.width}x{self.height}"
        return "unknown"


def probe_video(video_path: Path) -> Optional[VideoProbeMeta]:
    """Read exact video duration, resolution, audio presence, and AIGC container metadata via ffprobe."""
    ffprobe = settings.get_ffprobe()
    if not ffprobe or not video_path.is_file():
        return None

    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            check=True,
        )
        data = json.loads(proc.stdout or "{}")
    except Exception:
        return None

    fmt = data.get("format") or {}
    streams = data.get("streams") or []

    duration = 0.0
    try:
        duration = float(fmt.get("duration") or 0.0)
    except (TypeError, ValueError):
        pass

    width = 0
    height = 0
    fps = 0.0
    has_audio = False

    for st in streams:
        codec_type = st.get("codec_type")
        if codec_type == "video" and width == 0:
            width = int(st.get("width") or 0)
            height = int(st.get("height") or 0)
            if duration <= 0.0 and st.get("duration"):
                try:
                    duration = float(st["duration"])
                except (TypeError, ValueError):
                    pass
            r_rate = st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1"
            if "/" in str(r_rate):
                num, den = str(r_rate).split("/", 1)
                try:
                    if float(den) > 0:
                        fps = round(float(num) / float(den), 2)
                except ValueError:
                    pass
        elif codec_type == "audio":
            has_audio = True

    # Inspect container tags for explicit AIGC / C2PA signatures
    aigc_tag: Optional[str] = None
    tags = fmt.get("tags") or {}
    tag_dump = json.dumps(tags, ensure_ascii=False).lower()
    if any(k in tag_dump for k in ("aigc", "c2pa", "ai_generated", "synthetic_media")):
        for k, v in tags.items():
            if any(m in (k + str(v)).lower() for m in ("aigc", "c2pa", "ai_generated")):
                aigc_tag = f"容器元数据标记: {k}={str(v)[:80]}"
                break

    return VideoProbeMeta(
        duration_sec=round(duration, 2),
        width=width,
        height=height,
        fps=fps,
        has_audio=has_audio,
        aigc_metadata_tag=aigc_tag,
    )
