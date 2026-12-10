from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from videosearch.core.deps import get_db
from videosearch.services.media_health.service import (
    audit_and_heal_database_assets,
    get_connectors_runtime_status,
)

router = APIRouter(tags=["health"])


@router.get("/readyz")
def handle_readyz() -> dict[str, str]:
    return {"status": "ready"}


@router.get("/api/v1/health/connectors")
def handle_get_connectors_health() -> dict[str, Any]:
    return get_connectors_runtime_status()


@router.get("/api/v1/health/assets")
def handle_get_asset_health(db: Session = Depends(get_db)) -> dict[str, Any]:
    rep = audit_and_heal_database_assets(db, auto_fix=False)
    return {
        "ok": rep.broken_assets == 0,
        "total_videos": rep.total_videos,
        "valid_video_files": rep.valid_video_files,
        "total_assets": rep.total_assets,
        "valid_assets": rep.valid_assets,
        "healed_assets": rep.healed_assets,
        "broken_assets": rep.broken_assets,
        "complete_3view_entities": rep.complete_3view_entities,
        "total_physical_entities": rep.total_physical_entities,
        "issues": rep.issues,
    }


@router.post("/api/v1/health/verify-assets")
def handle_verify_and_heal_assets(db: Session = Depends(get_db)) -> dict[str, Any]:
    rep = audit_and_heal_database_assets(db, auto_fix=True)
    return {
        "ok": rep.broken_assets == 0,
        "total_assets": rep.total_assets,
        "valid_assets": rep.valid_assets,
        "healed_assets": rep.healed_assets,
        "broken_assets": rep.broken_assets,
        "complete_3view_entities": rep.complete_3view_entities,
        "total_physical_entities": rep.total_physical_entities,
        "issues": rep.issues,
    }
