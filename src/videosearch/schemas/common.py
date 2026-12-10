from __future__ import annotations

from typing import Generic, Optional, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class BaseResponse(BaseModel, Generic[T]):
    """Unified API response envelope (aligned with Xinying Engine `schemas/common.py`)."""

    code: int = Field(default=0, description="0 indicates success")
    message: str = Field(default="ok")
    data: Optional[T] = None


class HuntJobCreateRequest(BaseModel):
    query: str
    source: str = "bilibili"
    category: Optional[str] = None
    min_tier: str = "B"
    limit: int = 6
    max_harvest: int = 3
    max_rounds: int = 2
    landing_url: Optional[str] = None


class UrlIngestRequest(BaseModel):
    video_url: str
    category: Optional[str] = None
    landing_url: Optional[str] = None


class AssetAuditUpdateRequest(BaseModel):
    audit_status: str = "approved"
    audit_reason: str = "人工筛选调整"
