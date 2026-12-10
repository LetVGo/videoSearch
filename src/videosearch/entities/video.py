from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from videosearch.core.database import Base, utc_now


class Video(Base):
    __tablename__ = "videos"
    __table_args__ = (UniqueConstraint("dedup_key", name="uq_videos_dedup_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dedup_key: Mapped[str] = mapped_column(String(256), index=True)
    platform: Mapped[str] = mapped_column(String(64), index=True)
    platform_video_id: Mapped[str] = mapped_column(String(128))
    creator_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("creators.id"), index=True, nullable=True
    )
    promoted_entity_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("promoted_entities.id"), index=True, nullable=True
    )
    last_job_id: Mapped[Optional[str]] = mapped_column(
        String(32), ForeignKey("collection_jobs.id"), index=True, nullable=True
    )

    source_url: Mapped[str] = mapped_column(Text)
    landing_page_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    pinned_comment_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    is_title_generated: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    traffic_type: Mapped[str] = mapped_column(String(64), default="organic_viral", index=True)
    vertical_category: Mapped[str] = mapped_column(String(64), default="general_viral", index=True)
    sub_category: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)

    duration_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    resolution: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    bgm_music_id: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)
    bgm_title: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    avg_shot_len_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    cuts_first_3s: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    opening_audio_peak_db: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ai_disclosure: Mapped[str] = mapped_column(String(128), default="视频中未标明", index=True)
    local_video_rel_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cover_image_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    file_sha256: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)

    latest_views: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    latest_likes: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    latest_favorites: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    latest_comments: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    latest_shares: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    impressions_range: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    active_ad_days: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    ad_variant_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    disclosed_cvr: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    platform_cvr_tier: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    watch_72h_active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class VideoMetricSnapshot(Base):
    __tablename__ = "video_metric_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[int] = mapped_column(Integer, ForeignKey("videos.id"), index=True)
    views: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    likes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    favorites: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    comments: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    shares: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    active_ad_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    ad_variant_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class ViralEvaluation(Base):
    __tablename__ = "viral_evaluations"
    __table_args__ = (UniqueConstraint("video_id", name="uq_viral_eval_video_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[int] = mapped_column(Integer, ForeignKey("videos.id"), index=True)
    scoring_track: Mapped[str] = mapped_column(String(64), default="organic_track")
    viral_tier: Mapped[str] = mapped_column(String(16), default="C", index=True)
    viral_score: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    breakout_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    weighted_engagement_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    daily_velocity_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ad_longevity_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    matched_reasons_json: Mapped[str] = mapped_column(Text, default="[]")
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class VideoAnalysis(Base):
    __tablename__ = "video_analyses"
    __table_args__ = (UniqueConstraint("video_id", name="uq_video_analysis_video_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[int] = mapped_column(Integer, ForeignKey("videos.id"), index=True)
    summary_overview: Mapped[str] = mapped_column(Text)
    hook_type: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)
    hook_first_3s_desc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    speech_wpm: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    creative_format: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)
    value_proposition: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    proof_mechanism: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    audience_motivation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    viral_formula: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    compliance_flags_json: Mapped[str] = mapped_column(Text, default="[]")
    extracted_qr_urls_json: Mapped[str] = mapped_column(Text, default="[]")
    extracted_search_passcodes_json: Mapped[str] = mapped_column(Text, default="[]")
    transcript_full_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ocr_highlights_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ocr_raw_json: Mapped[Optional[str]] = mapped_column(Text, default="[]", nullable=True)
    model_name: Mapped[str] = mapped_column(String(128), default="host-agent")
    analyzed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class VideoSegment(Base):
    __tablename__ = "video_segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[int] = mapped_column(Integer, ForeignKey("videos.id"), index=True)
    seq_order: Mapped[int] = mapped_column(Integer, default=1)
    start_sec: Mapped[float] = mapped_column(Float, default=0.0)
    end_sec: Mapped[float] = mapped_column(Float, default=3.0)
    segment_role: Mapped[str] = mapped_column(String(64), default="hook")
    visual_description: Mapped[str] = mapped_column(Text)
    dialogue_or_caption: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    primary_asset_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("video_assets.id"), nullable=True
    )


class VideoAsset(Base):
    __tablename__ = "video_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("videos.id"), index=True, nullable=True
    )
    entity_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("promoted_entities.id"), index=True, nullable=True
    )
    asset_type: Mapped[str] = mapped_column(String(64), index=True)
    asset_slot: Mapped[str] = mapped_column(String(64), default="keyframe")
    provenance: Mapped[str] = mapped_column(String(64), default="video_lossless_frame")
    original_source_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    width_px: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    height_px: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    timestamp_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    angle_or_ui_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sharpness_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    local_rel_path: Mapped[str] = mapped_column(Text)

    # Audit & selection metadata (100% original images preserved; background cutout removed)
    audit_status: Mapped[str] = mapped_column(String(64), default="approved", index=True)
    audit_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    detected_angle: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    subject_bbox_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Retained nullable columns for existing SQLite backward compatibility only
    clean_cutout_rel_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    transparent_png_rel_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
