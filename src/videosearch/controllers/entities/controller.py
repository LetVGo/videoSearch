from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from videosearch.core.deps import get_db
from videosearch.schemas.common import AssetAuditUpdateRequest
from videosearch.services.grounding.service import update_asset_audit_status

router = APIRouter(prefix="/api/v1/assets", tags=["entities"])


@router.post("/{asset_id}/audit")
def handle_update_asset_audit(
    asset_id: int,
    req: AssetAuditUpdateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    asset = update_asset_audit_status(
        db, asset_id=asset_id, audit_status=req.audit_status, audit_reason=req.audit_reason
    )
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    return {"status": "ok", "asset_id": asset_id, "audit_status": asset.audit_status}
