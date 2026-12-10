from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from videosearch.config import settings


@dataclass
class QrScanSummary:
    qr_urls: list[str] = field(default_factory=list)
    qr_raw_texts: list[str] = field(default_factory=list)
    sun_code_emblem_rel_paths: list[str] = field(default_factory=list)
    sun_code_notes: list[str] = field(default_factory=list)


def _sharpen_upscale(bgr: np.ndarray, scale: float = 2.2) -> np.ndarray:
    h, w = bgr.shape[:2]
    if h < 16 or w < 16:
        return bgr
    up = cv2.resize(bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_CUBIC)
    blur = cv2.GaussianBlur(up, (0, 0), sigmaX=1.2)
    return cv2.addWeighted(up, 1.55, blur, -0.55, 0)


def _decode_standard_qr_from_bgr(bgr: np.ndarray) -> list[str]:
    """Decode ISO QR codes using OpenCV 5 ArUco-enhanced QR detector + multi-patch corner upscaling."""
    found: list[str] = []
    detectors = []
    if hasattr(cv2, "QRCodeDetectorAruco"):
        try:
            detectors.append(cv2.QRCodeDetectorAruco())
        except Exception:
            pass
    detectors.append(cv2.QRCodeDetector())

    h, w = bgr.shape[:2]
    patches: list[np.ndarray] = [bgr]

    # Add 5 high-probability short-video CTA QR zones (4 corners + bottom-center CTA card)
    cw = max(80, int(w * 0.42))
    ch = max(80, int(h * 0.36))
    rois = [
        bgr[max(0, h - ch) : h, max(0, w - cw) : w],
        bgr[max(0, h - ch) : h, 0:cw],
        bgr[0:ch, max(0, w - cw) : w],
        bgr[0:ch, 0:cw],
        bgr[max(0, h - int(h * 0.45)) : h, int(w * 0.2) : int(w * 0.8)],
    ]
    for r in rois:
        if r.size > 0 and min(r.shape[:2]) >= 36:
            patches.append(r)
            rh, rw = r.shape[:2]
            patches.append(cv2.resize(r, (rw * 2, rh * 2), interpolation=cv2.INTER_LINEAR))
            patches.append(_sharpen_upscale(r, scale=2.2))

    for patch in patches:
        for det in detectors:
            try:
                ok, decoded_info, _, _ = det.detectAndDecodeMulti(patch)
                if ok and decoded_info:
                    for item in decoded_info:
                        s = (item or "").strip()
                        if s and s not in found:
                            found.append(s)
            except Exception:
                try:
                    s, _, _ = det.detectAndDecode(patch)
                    s = (s or "").strip()
                    if s and s not in found:
                        found.append(s)
                except Exception:
                    continue
        if found:
            break
    return found


def _detect_wechat_sun_code_emblem(
    bgr: np.ndarray,
    out_dir: Path,
    tag_prefix: str,
) -> Optional[str]:
    """Detect circular WeChat Mini-Program 'Sun Code' radial pattern & crop its center brand logo.

    Note: WeChat circular Sun Codes encode proprietary `scene` tokens (non-ISO matrix) and cannot be
    decoded offline into HTTP URLs. Verification checks the bright circular carrier + high-frequency
    radial dot annulus (`0.48r .. 0.90r`) around a distinct central emblem (`0 .. 0.40r`).
    """
    h, w = bgr.shape[:2]
    if min(h, w) < 140:
        return None

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 1.2)
    min_r = max(26, int(min(h, w) * 0.045))
    max_r = min(220, int(min(h, w) * 0.26))
    if max_r <= min_r:
        return None

    circles = cv2.HoughCircles(
        blurred,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=max(48, min_r * 2),
        param1=110,
        param2=38,
        minRadius=min_r,
        maxRadius=max_r,
    )
    if circles is None:
        return None

    yy, xx = np.ogrid[:h, :w]
    for cx_f, cy_f, r_f in circles[0][:8]:
        cx, cy, r = int(round(cx_f)), int(round(cy_f)), int(round(r_f))
        if cx - r < 2 or cy - r < 2 or cx + r >= w - 2 or cy + r >= h - 2:
            continue

        dist2 = (xx - cx) ** 2 + (yy - cy) ** 2
        annulus_mask = (dist2 >= int((0.48 * r) ** 2)) & (dist2 <= int((0.90 * r) ** 2))
        if int(np.count_nonzero(annulus_mask)) < 200:
            continue

        ann_pixels = gray[annulus_mask]
        p85 = float(np.percentile(ann_pixels, 85))
        std_val = float(np.std(ann_pixels))
        dark_dot_ratio = float(np.mean(ann_pixels < 125))

        # Radial dot annulus signature: bright white disc carrier + dense dark radial dots/rays
        if p85 < 195.0 or std_val < 46.0 or not (0.14 <= dark_dot_ratio <= 0.56):
            continue

        # Also check high Laplacian edge density inside annulus (distinguishes fine radial code dots from smooth logos)
        roi_gray = gray[cy - r : cy + r, cx - r : cx + r]
        lap_var = float(cv2.Laplacian(roi_gray, cv2.CV_32F).var())
        if lap_var < 950.0:
            continue

        # Outer ring outside radius (`1.04r .. 1.18r` at 4 diagonal corners of bounding square):
        # A circular Sun Code has non-code background outside radius r, whereas a square QR fills its corners.
        diag_d2_low = int((1.05 * r) ** 2)
        diag_d2_high = int((1.25 * r) ** 2)
        corner_ring = (
            (np.abs(xx - cx) <= int(1.15 * r))
            & (np.abs(yy - cy) <= int(1.15 * r))
            & (dist2 >= diag_d2_low)
            & (dist2 <= diag_d2_high)
        )
        if int(np.count_nonzero(corner_ring)) >= 40:
            # Square white QR quiet zones stay bright white (255) in square corners; circular discs drop off
            if float(np.mean(gray[corner_ring] > 235)) > 0.75:
                continue

        # Crop center brand emblem (`0 .. 0.44r`)
        er = max(14, int(round(r * 0.44)))
        emblem = bgr[max(0, cy - er) : min(h, cy + er), max(0, cx - er) : min(w, cx + er)]
        if emblem.size == 0:
            continue

        out_dir.mkdir(parents=True, exist_ok=True)
        emblem_path = (out_dir / f"{tag_prefix}_sun_code_emblem.png").resolve()
        cv2.imwrite(str(emblem_path), emblem)
        if emblem_path.is_file():
            data_root = settings.resolved_data_dir.resolve()
            if emblem_path.is_relative_to(data_root):
                return emblem_path.relative_to(data_root).as_posix()
            return emblem_path.as_posix()

    return None


def scan_frames_for_qr_and_sun_codes(
    frame_paths: list[Path],
    out_dir: Optional[Path] = None,
) -> QrScanSummary:
    """Scan opening/middle/closing keyframes for standard QR URLs and WeChat circular Sun-Code emblems."""
    summary = QrScanSummary()
    if not frame_paths:
        return summary

    # Prioritize closing CTA frames first, then opening & middle frames (cap to 5 frames for <80ms speed)
    ordered: list[Path] = []
    for p in reversed(frame_paths[-2:]):
        if p not in ordered:
            ordered.append(p)
    for p in frame_paths[:2]:
        if p not in ordered:
            ordered.append(p)
    mid = frame_paths[len(frame_paths) // 2]
    if mid not in ordered:
        ordered.append(mid)

    target_dir = out_dir or frame_paths[0].parent

    for idx, fp in enumerate(ordered[:5], start=1):
        if not fp.is_file():
            continue
        raw_bytes = np.fromfile(str(fp), dtype=np.uint8)
        bgr = cv2.imdecode(raw_bytes, cv2.IMREAD_COLOR)
        if bgr is None:
            continue

        # 1. Standard rectangular ISO QR codes
        decoded_list = _decode_standard_qr_from_bgr(bgr)
        for item in decoded_list:
            if re.match(r"^https?://", item, flags=re.I):
                if item not in summary.qr_urls:
                    summary.qr_urls.append(item)
            else:
                if item not in summary.qr_raw_texts:
                    summary.qr_raw_texts.append(item)

        # 2. Circular WeChat Mini-Program Sun Code center emblem extraction (only if frame had no standard QR)
        if not decoded_list and not summary.sun_code_emblem_rel_paths:
            emblem_rel = _detect_wechat_sun_code_emblem(bgr, out_dir=target_dir, tag_prefix=f"f{idx:02d}")
            if emblem_rel:
                summary.sun_code_emblem_rel_paths.append(emblem_rel)
                summary.sun_code_notes.append(f"画面检出微信小程序太阳码（中心品牌标: {emblem_rel}）")

    return summary
