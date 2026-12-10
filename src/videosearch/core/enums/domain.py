from __future__ import annotations

from enum import StrEnum


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class TrafficType(StrEnum):
    ORGANIC_VIRAL = "organic_viral"
    PAID_AD = "paid_ad"
    NATIVE_SPARK_AD = "native_spark_ad"


class VerticalCategory(StrEnum):
    FINANCE_MICROLOAN = "finance_microloan"
    SHORT_DRAMA = "short_drama"
    ECOMMERCE_PRODUCT = "ecommerce_product"
    PLAYABLE_GAME = "playable_game"
    AI_KNOWLEDGE_TOOL = "ai_knowledge_tool"
    GENERAL_VIRAL = "general_viral"


class ViralTier(StrEnum):
    S = "S"
    A = "A"
    B = "B"
    C = "C"


class ScoringTrack(StrEnum):
    ORGANIC_TRACK = "organic_track"
    AD_LONGEVITY_TRACK = "ad_longevity_track"


class EntityKind(StrEnum):
    PHYSICAL_PRODUCT = "physical_product"
    SOFTWARE_APP = "software_app"
    H5_LEAD_FORM = "h5_lead_form"
    SHORT_DRAMA_SERIES = "short_drama_series"
    PLAYABLE_GAME = "playable_game"


class AssetPackMode(StrEnum):
    PRODUCT_3VIEW_AND_REALSHOT = "product_3view_and_realshot"
    APP_ICON_SCREENS_AND_H5 = "app_icon_screens_and_h5"
    DRAMA_POSTER_AND_STILLS = "drama_poster_and_stills"


class AssetAuditStatus(StrEnum):
    APPROVED = "approved"
    REJECTED_NON_PRODUCT = "rejected_non_product"
    REJECTED_CLUTTER = "rejected_clutter"
    PENDING_AUDIT = "pending_audit"
