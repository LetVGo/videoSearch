from __future__ import annotations

from pathlib import Path

from dataclasses import dataclass, field


@dataclass
class FrameOcrItem:
    text: str
    confidence: float
    bbox: list[list[float]] = field(default_factory=list)


@dataclass
class VideoOcrSummary:
    lines: list[str] = field(default_factory=list)
    highlights_text: str = ""
    items: list[FrameOcrItem] = field(default_factory=list)


_OCR_ENGINE_CACHE = None


def _get_rapidocr_engine():
    global _OCR_ENGINE_CACHE
    if _OCR_ENGINE_CACHE is not None:
        return _OCR_ENGINE_CACHE
    try:
        from rapidocr_onnxruntime import RapidOCR

        _OCR_ENGINE_CACHE = RapidOCR()
        return _OCR_ENGINE_CACHE
    except Exception:
        return None


def run_ocr_on_keyframes(frame_paths: list[Path], max_frames: int = 4, min_conf: float = 0.68) -> VideoOcrSummary:
    """Run local ONNX PP-OCRv4 (`rapidocr-onnxruntime`) across opening/middle/closing keyframes
    to capture burned-in subtitles, product model codes, drama title cards, and APR disclosures.
    """
    summary = VideoOcrSummary()
    if not frame_paths:
        return summary

    engine = _get_rapidocr_engine()
    if engine is None:
        return summary

    # Sample opening hook frame, middle showcase frame, and closing CTA frame
    picks: list[Path] = []
    for p in (frame_paths[0], frame_paths[len(frame_paths) // 2], frame_paths[-1], *frame_paths[1:3]):
        if p.is_file() and p not in picks:
            picks.append(p)
        if len(picks) >= max_frames:
            break

    seen_lines: list[str] = []
    for fp in picks:
        try:
            result, _ = engine(str(fp))
            if not result:
                continue
            for row in result:
                if not row or len(row) < 3:
                    continue
                box, txt, conf = row[0], str(row[1] or "").strip(), float(row[2] or 0.0)
                if len(txt) < 2 or conf < min_conf:
                    continue
                summary.items.append(FrameOcrItem(text=txt, confidence=round(conf, 3), bbox=box))
                if txt not in seen_lines:
                    seen_lines.append(txt)
        except Exception:
            continue

    summary.lines = seen_lines
    summary.highlights_text = " | ".join(seen_lines[:24])
    return summary
