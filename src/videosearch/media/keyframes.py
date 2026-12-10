from __future__ import annotations

import math
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from videosearch.config import settings


@dataclass
class ExtractedFrame:
    timestamp_sec: float
    local_path: Path
    rel_path: str
    width: int
    height: int
    sharpness: float
    role: str  # hook_frame | scene_keyframe


@dataclass
class KeyframeBundle:
    frames: list[ExtractedFrame] = field(default_factory=list)
    contact_sheet_path: Optional[Path] = None
    contact_sheet_rel_path: Optional[str] = None
    corners_check_path: Optional[Path] = None
    corners_check_rel_path: Optional[str] = None
    scene_cut_timestamps: list[float] = field(default_factory=list)
    cuts_first_3s: int = 0
    avg_shot_len_sec: Optional[float] = None


def compute_image_sharpness(img: Image.Image) -> float:
    """Compute Laplacian variance sharpness score using pure Pillow + NumPy (no OpenCV binary needed)."""
    gray = np.asarray(img.convert("L"), dtype=np.float32)
    if gray.shape[0] < 4 or gray.shape[1] < 4:
        return 0.0
    lap = (
        gray[:-2, 1:-1]
        + gray[2:, 1:-1]
        + gray[1:-1, :-2]
        + gray[1:-1, 2:]
        - 4.0 * gray[1:-1, 1:-1]
    )
    return round(float(np.var(lap)), 2)


def detect_scene_cuts(video_path: Path, threshold: float = 0.23, max_scan_sec: float = 90.0) -> list[float]:
    """Use downscaled FFmpeg scene detection filter to locate exact cut timestamps rapidly."""
    ffmpeg = settings.get_ffmpeg()
    if not ffmpeg or not video_path.is_file():
        return []
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-t",
        f"{max_scan_sec:.1f}",
        "-i",
        str(video_path),
        "-vf",
        f"scale=320:-2,select='gt(scene,{threshold})',showinfo",
        "-an",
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
            timeout=60,
            check=False,
        )
        pts_matches = re.findall(r"pts_time:([0-9]+(?:\.[0-9]+)?)", proc.stderr or "")
        cuts = sorted({round(float(t), 2) for t in pts_matches if float(t) > 0.15})
        return cuts
    except Exception:
        return []


def extract_single_frame(video_path: Path, ts_sec: float, out_path: Path) -> bool:
    ffmpeg = settings.get_ffmpeg()
    if not ffmpeg:
        return False
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, ts_sec):.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-q:v",
        "2",
        "-y",
        str(out_path),
    ]
    try:
        subprocess.run(cmd, capture_output=True, timeout=20, check=False)
        return out_path.is_file() and out_path.stat().st_size > 1000
    except Exception:
        return False


def extract_keyframe_bundle(
    video_path: Path,
    dedup_key: str,
    duration_sec: float,
    max_keyframes: int = 9,
) -> KeyframeBundle:
    """Extract first-3s hook frames + sharpest scene keyframes + numbered Contact Sheet + corner watermark crop."""
    safe_dir_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", dedup_key).strip("_")
    out_dir = settings.frames_dir / safe_dir_name
    out_dir.mkdir(parents=True, exist_ok=True)

    dur = max(duration_sec, 1.0)
    scan_window = min(dur, 90.0)
    cuts = detect_scene_cuts(video_path, max_scan_sec=scan_window)
    cuts_3s = sum(1 for t in cuts if t <= 3.0)
    asl = round(scan_window / float(len(cuts) + 1), 2)

    # 1. Mandatory first-3-seconds hook timestamps
    hook_ts = [t for t in (0.3, 1.2, 2.5) if t < dur - 0.1]
    if not hook_ts:
        hook_ts = [round(dur * 0.2, 2)]

    # 2. Scene midpoint / post-cut timestamps across remainder of video
    body_candidates: list[float] = []
    for c in cuts:
        probe_t = min(dur - 0.2, round(c + 0.35, 2))
        if probe_t > 2.8:
            body_candidates.append(probe_t)

    # Supplement with uniform grid so talking-head / single-shot videos also get full coverage
    remaining_slots = max(3, max_keyframes - len(hook_ts))
    if len(body_candidates) < remaining_slots and dur > 3.2:
        step = (dur - 3.0) / float(remaining_slots + 1)
        for i in range(1, remaining_slots + 1):
            body_candidates.append(round(3.0 + i * step, 2))

    # Deduplicate timestamps closer than 0.7s
    all_targets: list[tuple[float, str]] = [(t, "hook_frame") for t in hook_ts]
    for t in sorted(set(body_candidates)):
        if all(abs(t - existing_t) >= 0.7 for existing_t, _ in all_targets):
            all_targets.append((t, "scene_keyframe"))

    # Keep within cap while preserving start, middle, and CTA ending
    if len(all_targets) > max_keyframes:
        hooks = [x for x in all_targets if x[1] == "hook_frame"]
        others = [x for x in all_targets if x[1] != "hook_frame"]
        need = max(1, max_keyframes - len(hooks))
        idxs = np.linspace(0, len(others) - 1, num=need, dtype=int)
        all_targets = hooks + [others[i] for i in sorted(set(idxs))]

    extracted: list[ExtractedFrame] = []
    for idx, (ts, role) in enumerate(sorted(all_targets, key=lambda x: x[0]), start=1):
        fname = f"frame_{idx:02d}_t{ts:05.1f}s.jpg"
        fpath = out_dir / fname
        if extract_single_frame(video_path, ts, fpath):
            try:
                with Image.open(fpath) as im:
                    w, h = im.size
                    sharp = compute_image_sharpness(im)
                extracted.append(
                    ExtractedFrame(
                        timestamp_sec=ts,
                        local_path=fpath,
                        rel_path=fpath.relative_to(settings.resolved_data_dir).as_posix(),
                        width=w,
                        height=h,
                        sharpness=sharp,
                        role=role,
                    )
                )
            except Exception:
                continue

    cs_path: Optional[Path] = None
    cs_rel: Optional[str] = None
    corners_path: Optional[Path] = None
    corners_rel: Optional[str] = None

    if extracted:
        cs_path = out_dir / "contact_sheet.jpg"
        _build_contact_sheet(extracted, cs_path)
        if cs_path.is_file():
            cs_rel = cs_path.relative_to(settings.resolved_data_dir).as_posix()

        corners_path = out_dir / "corners_ai_qr_check.jpg"
        _build_corners_sheet(extracted, corners_path)
        if corners_path.is_file():
            corners_rel = corners_path.relative_to(settings.resolved_data_dir).as_posix()

    return KeyframeBundle(
        frames=extracted,
        contact_sheet_path=cs_path,
        contact_sheet_rel_path=cs_rel,
        corners_check_path=corners_path,
        corners_check_rel_path=corners_rel,
        scene_cut_timestamps=cuts,
        cuts_first_3s=cuts_3s,
        avg_shot_len_sec=asl,
    )


def _build_contact_sheet(frames: list[ExtractedFrame], out_path: Path, cols: int = 3) -> None:
    """Compose numbered contact sheet with burned-in second timestamps for accurate VLM grounding."""
    rows = math.ceil(len(frames) / float(cols))
    thumb_w = 380
    first = frames[0]
    aspect = (first.height / float(first.width)) if first.width else 1.77
    thumb_h = max(210, min(640, int(thumb_w * aspect)))
    header_h = 28

    canvas = Image.new("RGB", (cols * thumb_w, rows * (thumb_h + header_h)), (18, 20, 26))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()

    for idx, fr in enumerate(frames):
        r = idx // cols
        c = idx % cols
        x0 = c * thumb_w
        y0 = r * (thumb_h + header_h)

        # Header bar
        bar_color = (180, 65, 35) if fr.role == "hook_frame" else (36, 44, 58)
        draw.rectangle([x0, y0, x0 + thumb_w - 2, y0 + header_h], fill=bar_color)
        mins = int(fr.timestamp_sec // 60)
        secs = fr.timestamp_sec % 60.0
        label = f"#F{idx + 1:02d} @ {mins:02d}:{secs:04.1f}s [{fr.role.upper()}]"
        draw.text((x0 + 8, y0 + 7), label, fill=(255, 255, 255), font=font)

        with Image.open(fr.local_path) as im:
            resized = im.convert("RGB").resize((thumb_w - 4, thumb_h - 4), Image.Resampling.LANCZOS)
            canvas.paste(resized, (x0 + 2, y0 + header_h + 2))

    canvas.save(out_path, format="JPEG", quality=88)


def _build_corners_sheet(frames: list[ExtractedFrame], out_path: Path) -> None:
    """Zoom into 4 corners of opening & closing frames to catch tiny AI watermarks and QR codes."""
    sample_frames = [frames[0], frames[len(frames) // 2], frames[-1]] if len(frames) >= 3 else [frames[0]]
    patch_w, patch_h = 280, 140
    canvas = Image.new("RGB", (patch_w * 4, patch_h * len(sample_frames)), (15, 15, 15))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()

    for row_idx, fr in enumerate(sample_frames):
        with Image.open(fr.local_path) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size
            cw = max(80, int(w * 0.34))
            ch = max(50, int(h * 0.16))
            boxes = [
                ("TL", (0, 0, cw, ch)),
                ("TR", (max(0, w - cw), 0, w, ch)),
                ("BL", (0, max(0, h - ch), cw, h)),
                ("BR", (max(0, w - cw), max(0, h - ch), w, h)),
            ]
            for col_idx, (tag, box) in enumerate(boxes):
                crop = rgb.crop(box).resize((patch_w - 2, patch_h - 2), Image.Resampling.LANCZOS)
                x0 = col_idx * patch_w
                y0 = row_idx * patch_h
                canvas.paste(crop, (x0 + 1, y0 + 1))
                draw.rectangle([x0, y0, x0 + 84, y0 + 18], fill=(0, 0, 0))
                draw.text((x0 + 4, y0 + 3), f"{fr.timestamp_sec:.1f}s-{tag}", fill=(255, 230, 100), font=font)

    canvas.save(out_path, format="JPEG", quality=90)
