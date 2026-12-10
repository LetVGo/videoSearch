from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from videosearch.core.deps import get_db
from videosearch.services.analysis.service import refresh_watch_72h_queue, synthesize_viral_insights

router = APIRouter(prefix="/api/v1", tags=["insights"])


@router.get("/insights/synthesize")
def handle_get_synthesized_insights(
    category: Optional[str] = Query(default=None),
    job_id: Optional[str] = Query(default=None),
    min_tier: str = Query(default="C"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return synthesize_viral_insights(db, category=category or None, job_id=job_id or None, min_tier=min_tier)


@router.post("/watch/refresh")
def handle_refresh_watch_72h(db: Session = Depends(get_db)) -> dict[str, Any]:
    items = refresh_watch_72h_queue(db)
    return {"status": "ok", "count": len(items), "items": items}
