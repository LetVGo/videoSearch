from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Optional

from videosearch.config import settings


def analyze_opening_audio_peak_db(video_path: Path, window_sec: float = 2.0) -> Optional[float]:
    """Measure peak audio dB in the first 2 seconds to detect sound-effect hooks (e.g. notification chime)."""
    ffmpeg = settings.get_ffmpeg()
    if not ffmpeg or not video_path.is_file():
        return None
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-t",
        f"{window_sec:.1f}",
        "-i",
        str(video_path),
        "-af",
        "volumedetect",
        "-vn",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        m = re.search(r"max_volume:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dB", proc.stderr or "")
        if m:
            return round(float(m.group(1)), 1)
    except Exception:
        return None
    return None


def estimate_speech_wpm(transcript_text: Optional[str], duration_sec: Optional[float]) -> Optional[int]:
    """Estimate speaking rate (Chinese chars + English words per minute)."""
    if not transcript_text or not duration_sec or duration_sec <= 2.0:
        return None
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", transcript_text))
    en_words = len(re.findall(r"[A-Za-z0-9]+", transcript_text))
    units = cjk_chars + en_words
    if units < 5:
        return None
    return int(round((units / float(duration_sec)) * 60.0))
