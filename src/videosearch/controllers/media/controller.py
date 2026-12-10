from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from videosearch.media.validator import normalize_data_rel_path

router = APIRouter(tags=["media"])

_EXPLICIT_MEDIA_TYPES: dict[str, str] = {
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".mp4": "video/mp4",
}


@router.get("/media/{rel_path:path}")
def handle_stream_local_media(rel_path: str) -> FileResponse:
    """Serve local MP4 videos (with native HTTP Range 206 support) and verified master original images."""
    _, target, _ = normalize_data_rel_path(rel_path)
    if not target or not target.is_file():
        raise HTTPException(status_code=404, detail="Media asset not found")
    mtype = _EXPLICIT_MEDIA_TYPES.get(target.suffix.lower())
    return FileResponse(target, media_type=mtype)
