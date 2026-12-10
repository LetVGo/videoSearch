from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from videosearch.core.deps import get_db
from videosearch.services.export.service import export_remake_kit
from videosearch.services.video.service import (
    enrich_video_asr_ocr_qr,
    get_library_stats,
    get_video_detail_dto,
    list_multi_sheet_table_dto,
    list_videos_summary,
)

router = APIRouter(prefix="/api/v1", tags=["videos"])


@router.get("/stats")
def handle_get_stats(db: Session = Depends(get_db)) -> dict[str, Any]:
    return get_library_stats(db)


@router.get("/videos")
def handle_list_videos(
    category: Optional[str] = Query(default=None),
    tier: Optional[str] = Query(default=None),
    traffic_type: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return list_videos_summary(db, category=category, tier=tier, traffic_type=traffic_type, q=q)


@router.get("/videos-table")
def handle_list_videos_multi_sheet(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return list_multi_sheet_table_dto(db)


@router.get("/videos/{video_id}")
def handle_get_video_detail(video_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    dto = get_video_detail_dto(db, video_id)
    if not dto:
        raise HTTPException(status_code=404, detail="Video not found")
    return dto


@router.post("/videos/{video_id}/transcribe")
def handle_transcribe_video(video_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    res = enrich_video_asr_ocr_qr(db, video_id)
    if res is None:
        raise HTTPException(status_code=404, detail="Video not found")
    return res


@router.post("/videos/{video_id}/remake-kit")
def handle_create_remake_kit(video_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    kit_dir = export_remake_kit(db, video_id)
    if not kit_dir:
        raise HTTPException(status_code=404, detail="Video not found")
    return {"status": "ok", "kit_dir": str(kit_dir)}
