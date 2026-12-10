from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Field, SQLModel, UniqueConstraint


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class CollectionJob(SQLModel, table=True):
    __tablename__ = "collection_jobs"

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12], primary_key=True)
    query_prompt: str
    target_categories_json: str = Field(default="[]")
    connectors_json: str = Field(default="[]")
    status: str = Field(default="pending", index=True)  # pending | running | completed | failed
    discovered_count: int = Field(default=0)
    viral_passed_count: int = Field(default=0)
    analyzed_count: int = Field(default=0)
    synthesis_report_md: Optional[str] = Field(default=None)
    error_message: Optional[str] = Field(default=None)
    created_at: datetime = Field(default_factory=utc_now)
    completed_at: Optional[datetime] = Field(default=None)


class Creator(SQLModel, table=True):
    __tablename__ = "creators"
    __table_args__ = (
        UniqueConstraint("platform", "platform_creator_id", name="uq_creator_platform_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    platform: str = Field(index=True)
    platform_creator_id: str = Field(index=True)
    handle_or_name: str
    avatar_url: Optional[str] = None
    profile_url: Optional[str] = None
    bio_text: Optional[str] = None
    bio_official_site_url: Optional[str] = None
    storefront_url: Optional[str] = None
    follower_count: Optional[int] = None
    median_views_baseline: Optional[float] = None
    median_likes_baseline: Optional[float] = None
    updated_at: datetime = Field(default_factory=utc_now)


class PromotedEntity(SQLModel, table=True):
    """Canonical hub entity (1 Entity <-> N Viral Videos): Product SKU, App, H5 Form, or Short Drama."""

    __tablename__ = "promoted_entities"
    __table_args__ = (UniqueConstraint("entity_key", name="uq_promoted_entity_key"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    entity_key: str = Field(
        index=True,
        description="Normalized unique key, e.g. sku:anker:a1654 | app:cn:duxiaoman | drama:reelshort:xxx",
    )
    entity_kind: str = Field(
        index=True,
        description="physical_product | software_app | h5_lead_form | short_drama_series | playable_game",
    )
    canonical_name: str = Field(index=True)
    brand_or_developer: Optional[str] = Field(default=None, index=True)
    model_or_bundle_id: Optional[str] = None
    seller_price_display: Optional[str] = None
    source_wholesale_price: Optional[str] = None
    official_site_url: Optional[str] = None
    primary_store_url: Optional[str] = None
    wholesale_or_alt_urls_json: str = Field(default="[]")
    asset_pack_mode: str = Field(
        default="product_3view_and_realshot",
        description="product_3view_and_realshot | app_icon_screens_and_h5 | drama_poster_and_stills",
    )
    match_level: str = Field(
        default="exact_match",
        description="exact_match | generic_whitelabel | category_only",
    )
    grounding_confidence: float = Field(default=0.0)
    evidence_chain_json: str = Field(default="[]")
    extra_metadata_json: str = Field(default="{}")
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class Video(SQLModel, table=True):
    __tablename__ = "videos"
    __table_args__ = (UniqueConstraint("dedup_key", name="uq_videos_dedup_key"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    dedup_key: str = Field(index=True)
    platform: str = Field(index=True)
    platform_video_id: str
    creator_id: Optional[int] = Field(default=None, foreign_key="creators.id", index=True)
    promoted_entity_id: Optional[int] = Field(
        default=None, foreign_key="promoted_entities.id", index=True
    )
    last_job_id: Optional[str] = Field(
        default=None, foreign_key="collection_jobs.id", index=True
    )

    source_url: str
    landing_page_url: Optional[str] = None
    pinned_comment_url: Optional[str] = None
    title: str
    is_title_generated: bool = Field(default=False)
    description: Optional[str] = None

    # 3D orthogonal taxonomy
    traffic_type: str = Field(
        default="organic_viral",
        index=True,
        description="organic_viral | paid_ad | native_spark_ad",
    )
    vertical_category: str = Field(
        default="general_viral",
        index=True,
        description="finance_microloan | short_drama | ecommerce_product | playable_game | ai_knowledge_tool | general_viral",
    )
    sub_category: Optional[str] = Field(default=None, index=True)

    # Media & Audio/Pacing DNA
    duration_sec: Optional[float] = None
    resolution: Optional[str] = None
    bgm_music_id: Optional[str] = Field(default=None, index=True)
    bgm_title: Optional[str] = None
    avg_shot_len_sec: Optional[float] = None
    cuts_first_3s: Optional[int] = None
    opening_audio_peak_db: Optional[float] = None
    ai_disclosure: str = Field(default="视频中未标明", index=True)
    local_video_rel_path: Optional[str] = None
    cover_image_url: Optional[str] = None
    file_sha256: Optional[str] = Field(default=None, index=True)

    # Latest metrics snapshot columns for fast sorting
    latest_views: Optional[int] = Field(default=None, index=True)
    latest_likes: Optional[int] = Field(default=None, index=True)
    latest_favorites: Optional[int] = None
    latest_comments: Optional[int] = None
    latest_shares: Optional[int] = None
    impressions_range: Optional[str] = None
    active_ad_days: Optional[int] = Field(default=None, index=True)
    ad_variant_count: Optional[int] = None
    disclosed_cvr: Optional[float] = None
    platform_cvr_tier: Optional[str] = None

    watch_72h_active: bool = Field(default=False, index=True)
    published_at: Optional[datetime] = Field(default=None, index=True)
    collected_at: datetime = Field(default_factory=utc_now)


class VideoMetricSnapshot(SQLModel, table=True):
    __tablename__ = "video_metric_snapshots"

    id: Optional[int] = Field(default=None, primary_key=True)
    video_id: int = Field(foreign_key="videos.id", index=True)
    views: Optional[int] = None
    likes: Optional[int] = None
    favorites: Optional[int] = None
    comments: Optional[int] = None
    shares: Optional[int] = None
    active_ad_days: Optional[int] = None
    ad_variant_count: Optional[int] = None
    captured_at: datetime = Field(default_factory=utc_now, index=True)


class ViralEvaluation(SQLModel, table=True):
    __tablename__ = "viral_evaluations"
    __table_args__ = (UniqueConstraint("video_id", name="uq_viral_eval_video_id"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    video_id: int = Field(foreign_key="videos.id", index=True)
    scoring_track: str = Field(default="organic_track")  # organic_track | ad_longevity_track
    viral_tier: str = Field(default="C", index=True)  # S | A | B | C
    viral_score: float = Field(default=0.0, index=True)
    breakout_ratio: Optional[float] = None
    weighted_engagement_rate: Optional[float] = None
    daily_velocity_score: Optional[float] = None
    ad_longevity_score: Optional[float] = None
    matched_reasons_json: str = Field(default="[]")
    evaluated_at: datetime = Field(default_factory=utc_now)


class VideoAnalysis(SQLModel, table=True):
    __tablename__ = "video_analyses"
    __table_args__ = (UniqueConstraint("video_id", name="uq_video_analysis_video_id"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    video_id: int = Field(foreign_key="videos.id", index=True)
    summary_overview: str
    hook_type: Optional[str] = Field(default=None, index=True)
    hook_first_3s_desc: Optional[str] = None
    speech_wpm: Optional[int] = None
    creative_format: Optional[str] = Field(default=None, index=True)
    value_proposition: Optional[str] = None
    proof_mechanism: Optional[str] = None
    audience_motivation: Optional[str] = None
    viral_formula: Optional[str] = None
    compliance_flags_json: str = Field(default="[]")
    extracted_qr_urls_json: str = Field(default="[]")
    extracted_search_passcodes_json: str = Field(default="[]")
    transcript_full_text: Optional[str] = None
    ocr_highlights_text: Optional[str] = None
    model_name: str = Field(default="host-agent")
    analyzed_at: datetime = Field(default_factory=utc_now)


class VideoSegment(SQLModel, table=True):
    __tablename__ = "video_segments"

    id: Optional[int] = Field(default=None, primary_key=True)
    video_id: int = Field(foreign_key="videos.id", index=True)
    seq_order: int = Field(default=1)
    start_sec: float = Field(default=0.0)
    end_sec: float = Field(default=3.0)
    segment_role: str = Field(
        default="hook",
        description="hook | pain_point | selling_point | twist | proof | cta",
    )
    visual_description: str
    dialogue_or_caption: Optional[str] = None
    primary_asset_id: Optional[int] = Field(default=None, foreign_key="video_assets.id")


class VideoAsset(SQLModel, table=True):
    __tablename__ = "video_assets"

    id: Optional[int] = Field(default=None, primary_key=True)
    video_id: Optional[int] = Field(default=None, foreign_key="videos.id", index=True)
    entity_id: Optional[int] = Field(
        default=None, foreign_key="promoted_entities.id", index=True
    )
    asset_type: str = Field(
        index=True,
        description="contact_sheet | three_view_orig | real_shot_orig | app_icon | app_ui_screen | h5_long_shot | drama_poster | video_keyframe",
    )
    asset_slot: str = Field(
        default="keyframe",
        description="front | side | back_or_detail | real_shot | icon_1024 | store_screen | in_video_ui | h5_form | poster | hook_frame | contact_sheet",
    )
    provenance: str = Field(
        default="video_lossless_frame",
        description="official_site_orig | shopify_json_orig | amazon_1688_clean | manual_spec_sheet | app_store_orig | video_lossless_frame",
    )
    original_source_url: Optional[str] = None
    width_px: Optional[int] = None
    height_px: Optional[int] = None
    timestamp_sec: Optional[float] = None
    angle_or_ui_note: Optional[str] = None
    sharpness_score: Optional[float] = None
    local_rel_path: str

    # VLM Product-Identity Audit & Pure Subject Cutout fields
    audit_status: str = Field(
        default="approved",
        index=True,
        description="approved | rejected_non_product | rejected_clutter | pending_audit",
    )
    audit_reason: Optional[str] = None
    detected_angle: Optional[str] = None
    subject_bbox_json: Optional[str] = None
    clean_cutout_rel_path: Optional[str] = None
    transparent_png_rel_path: Optional[str] = None

    created_at: datetime = Field(default_factory=utc_now)
