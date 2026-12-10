from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image

from videosearch.core.config import settings


@dataclass
class FileValidationResult:
    ok: bool
    normalized_rel_path: Optional[str] = None
    abs_path: Optional[Path] = None
    width: Optional[int] = None
    height: Optional[int] = None
    byte_size: int = 0
    healed_path: bool = False
    error: Optional[str] = None


@dataclass
class AssetAuditReport:
    total_videos: int = 0
    valid_video_files: int = 0
    total_assets: int = 0
    valid_assets: int = 0
    healed_assets: int = 0
    broken_assets: int = 0
    complete_3view_entities: int = 0
    total_physical_entities: int = 0
    issues: list[str] = field(default_factory=list)


def normalize_data_rel_path(raw_path: Optional[str | Path]) -> tuple[Optional[str], Optional[Path], bool]:
    """Resolve a stored relative or absolute media path against `settings.resolved_data_dir`."""
    if not raw_path:
        return None, None, False

    data_root = settings.resolved_data_dir.resolve()
    media_root = settings.media_dir.resolve()
    raw_str = str(raw_path).strip().replace("\\", "/")

    p = Path(raw_str)
    if p.is_absolute():
        resolved = p.resolve()
        if resolved.is_relative_to(data_root) and resolved.is_file():
            rel = resolved.relative_to(data_root).as_posix()
            return rel, resolved, (rel != raw_str)
        return None, None, False

    rel_clean = raw_str.lstrip("/")
    cand_direct = (data_root / rel_clean).resolve()
    if cand_direct.is_relative_to(data_root) and cand_direct.is_file():
        norm = cand_direct.relative_to(data_root).as_posix()
        return norm, cand_direct, (norm != raw_str)

    cand_under_media = (media_root / rel_clean).resolve()
    if cand_under_media.is_relative_to(data_root) and cand_under_media.is_file():
        norm = cand_under_media.relative_to(data_root).as_posix()
        return norm, cand_under_media, True

    return None, None, False


def _looks_like_text_error_payload(head_bytes: bytes) -> bool:
    stripped = head_bytes.lstrip()[:64].lower()
    return stripped.startswith((b"<!doctype", b"<html", b"<?xml", b'{"error"', b'{"code"', b"access denied"))


def validate_image_asset_file(
    raw_path: Optional[str | Path],
    min_bytes: int = 800,
    min_dim: int = 80,
    deep_pixel_check: bool = False,
) -> FileValidationResult:
    """Verify image exists under data_dir, is not an HTML/JSON error page, and has valid dimensions."""
    norm_rel, abs_path, healed = normalize_data_rel_path(raw_path)
    if not norm_rel or not abs_path:
        return FileValidationResult(ok=False, error=f"文件不存在或路径越界: {raw_path}")

    try:
        size = abs_path.stat().st_size
    except OSError as exc:
        return FileValidationResult(ok=False, error=f"无法读取文件状态: {exc}")

    if size < min_bytes:
        return FileValidationResult(ok=False, byte_size=size, error=f"文件过小疑似截断 ({size}B < {min_bytes}B)")

    with abs_path.open("rb") as fh:
        head = fh.read(128)
    if _looks_like_text_error_payload(head):
        return FileValidationResult(ok=False, byte_size=size, error="文件内容为HTML/JSON错误页而非真实图片")

    try:
        if deep_pixel_check:
            with Image.open(abs_path) as im_verify:
                im_verify.verify()
        with Image.open(abs_path) as im:
            w, h = im.size
            if w < min_dim or h < min_dim:
                return FileValidationResult(
                    ok=False,
                    byte_size=size,
                    width=w,
                    height=h,
                    error=f"分辨率低于阈值 ({w}x{h} < {min_dim}px)",
                )
            if deep_pixel_check:
                sample = im.convert("RGB").resize((64, 64), Image.Resampling.NEAREST)
                arr = np.asarray(sample, dtype=np.float32)
                if float(np.std(arr)) < 1.0:
                    return FileValidationResult(
                        ok=False,
                        byte_size=size,
                        width=w,
                        height=h,
                        error="纯色空白异常帧 (像素标准差 < 1.0)",
                    )
    except Exception as exc:
        return FileValidationResult(ok=False, byte_size=size, error=f"图像解码损坏: {exc}")

    return FileValidationResult(
        ok=True,
        normalized_rel_path=norm_rel,
        abs_path=abs_path,
        width=w,
        height=h,
        byte_size=size,
        healed_path=healed,
    )


def validate_video_stream_file(raw_path: Optional[str | Path], min_bytes: int = 10_000) -> FileValidationResult:
    """Verify downloaded MP4 stream exists, is non-empty, and is not a disguised HTML/JSON page."""
    norm_rel, abs_path, healed = normalize_data_rel_path(raw_path)
    if not norm_rel or not abs_path:
        return FileValidationResult(ok=False, error=f"视频文件不存在: {raw_path}")

    size = abs_path.stat().st_size
    if size < min_bytes:
        return FileValidationResult(ok=False, byte_size=size, error=f"视频体积过小 ({size}B)")

    head = abs_path.read_bytes()[:128]
    if _looks_like_text_error_payload(head):
        return FileValidationResult(ok=False, byte_size=size, error="视频实为HTML/JSON反爬响应页")

    return FileValidationResult(
        ok=True,
        normalized_rel_path=norm_rel,
        abs_path=abs_path,
        byte_size=size,
        healed_path=healed,
    )
