from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class RawVideoCandidate(BaseModel):
    """Normalized Stage-1 candidate metadata output from any platform connector."""

    platform: str
    platform_video_id: str
    source_url: str
    download_url: Optional[str] = None
    landing_page_url: Optional[str] = None
    pinned_comment_url: Optional[str] = None

    title: str = ""
    description: Optional[str] = None
    duration_sec: Optional[float] = None
    cover_image_url: Optional[str] = None

    creator_id: str = "unknown"
    creator_name: str = "Unknown Creator"
    creator_profile_url: Optional[str] = None
    creator_avatar_url: Optional[str] = None
    creator_bio_url: Optional[str] = None
    creator_storefront_url: Optional[str] = None
    follower_count: Optional[int] = None

    traffic_type: str = "organic_viral"  # organic_viral | paid_ad | native_spark_ad
    seed_category: Optional[str] = None

    views: Optional[int] = None
    likes: Optional[int] = None
    favorites: Optional[int] = None
    comments: Optional[int] = None
    shares: Optional[int] = None

    impressions_range: Optional[str] = None
    active_ad_days: Optional[int] = None
    ad_variant_count: Optional[int] = None
    disclosed_cvr: Optional[float] = None
    platform_cvr_tier: Optional[str] = None

    bgm_music_id: Optional[str] = None
    bgm_title: Optional[str] = None
    subtitle_text: Optional[str] = None
    published_at: Optional[datetime] = None

    @property
    def dedup_key(self) -> str:
        return f"{self.platform}:{self.platform_video_id}"


class SegmentBreakdownItem(BaseModel):
    seq_order: int = 1
    start_sec: float = 0.0
    end_sec: float = 3.0
    segment_role: str = Field(
        default="hook",
        description="hook | pain_point | selling_point | twist | proof | cta",
    )
    visual_description: str
    dialogue_or_caption: Optional[str] = None


class CreativeAnalysisPayload(BaseModel):
    """Structured multimodal breakdown produced by External VLM or Host Agent Skill."""

    generated_title: Optional[str] = None
    vertical_category: Optional[str] = None
    sub_category: Optional[str] = None
    ai_disclosure: str = "视频中未标明"
    summary_overview: str
    hook_type: str
    hook_first_3s_desc: str
    creative_format: str
    value_proposition: str
    proof_mechanism: str
    audience_motivation: str
    viral_formula: str
    compliance_flags: list[str] = Field(default_factory=list)
    extracted_qr_urls: list[str] = Field(default_factory=list)
    extracted_search_passcodes: list[str] = Field(default_factory=list)
    ocr_highlights_text: Optional[str] = None
    transcript_full_text: Optional[str] = None
    speech_wpm_override: Optional[int] = None
    segments: list[SegmentBreakdownItem] = Field(default_factory=list)

    # Clues for Grounder Agent
    entity_kind_hint: Optional[str] = None  # physical_product | software_app | h5_lead_form | short_drama_series
    entity_name_clue: Optional[str] = None
    brand_or_developer_clue: Optional[str] = None
    model_or_sku_clue: Optional[str] = None
