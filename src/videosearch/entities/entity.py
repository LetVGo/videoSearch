from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from videosearch.core.database import Base, utc_now


class Creator(Base):
    __tablename__ = "creators"
    __table_args__ = (
        UniqueConstraint("platform", "platform_creator_id", name="uq_creator_platform_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(64), index=True)
    platform_creator_id: Mapped[str] = mapped_column(String(128), index=True)
    handle_or_name: Mapped[str] = mapped_column(String(256))
    avatar_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    profile_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    bio_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    bio_official_site_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    storefront_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    follower_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    median_views_baseline: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    median_likes_baseline: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class PromotedEntity(Base):
    """Canonical hub entity (1 Entity <-> N Viral Videos): Product SKU, App, H5 Form, or Short Drama."""

    __tablename__ = "promoted_entities"
    __table_args__ = (UniqueConstraint("entity_key", name="uq_promoted_entity_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_key: Mapped[str] = mapped_column(String(256), index=True)
    entity_kind: Mapped[str] = mapped_column(String(64), index=True)
    canonical_name: Mapped[str] = mapped_column(String(512), index=True)
    brand_or_developer: Mapped[Optional[str]] = mapped_column(String(256), index=True, nullable=True)
    model_or_bundle_id: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    seller_price_display: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    source_wholesale_price: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    official_site_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    primary_store_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    wholesale_or_alt_urls_json: Mapped[str] = mapped_column(Text, default="[]")
    asset_pack_mode: Mapped[str] = mapped_column(String(64), default="product_3view_and_realshot")
    match_level: Mapped[str] = mapped_column(String(64), default="exact_match")
    grounding_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    evidence_chain_json: Mapped[str] = mapped_column(Text, default="[]")
    extra_metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
