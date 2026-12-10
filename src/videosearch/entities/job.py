from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from videosearch.core.database import Base, utc_now


class CollectionJob(Base):
    __tablename__ = "collection_jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid.uuid4().hex[:12])
    query_prompt: Mapped[str] = mapped_column(String(512))
    target_categories_json: Mapped[str] = mapped_column(Text, default="[]")
    connectors_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    progress_stage: Mapped[Optional[str]] = mapped_column(String(64), default="pending", nullable=True)
    events_log_json: Mapped[Optional[str]] = mapped_column(Text, default="[]", nullable=True)
    discovered_count: Mapped[int] = mapped_column(Integer, default=0)
    viral_passed_count: Mapped[int] = mapped_column(Integer, default=0)
    analyzed_count: Mapped[int] = mapped_column(Integer, default=0)
    synthesis_report_md: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
