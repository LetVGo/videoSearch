"""Explicit ORM entity registry aggregator (Xinying Engine convention).

Every ORM entity class MUST be explicitly imported here so `configure_mappers()` and Alembic
discover all tables deterministically without dynamic runtime reflection.
"""

from videosearch.core.database import utc_now
from videosearch.entities.entity import Creator, PromotedEntity
from videosearch.entities.job import CollectionJob
from videosearch.entities.video import (
    Video,
    VideoAnalysis,
    VideoAsset,
    VideoMetricSnapshot,
    VideoSegment,
    ViralEvaluation,
)

__all__ = [
    "CollectionJob",
    "Creator",
    "PromotedEntity",
    "Video",
    "VideoAnalysis",
    "VideoAsset",
    "VideoMetricSnapshot",
    "VideoSegment",
    "ViralEvaluation",
    "utc_now",
]
