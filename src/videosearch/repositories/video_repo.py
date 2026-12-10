from __future__ import annotations

from typing import Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from videosearch.entities.video import (
    Video,
    VideoAnalysis,
    VideoMetricSnapshot,
    VideoSegment,
    ViralEvaluation,
)
from videosearch.repositories.base import BaseRepo


class VideoRepo(BaseRepo[Video]):
    def __init__(self) -> None:
        super().__init__(Video)

    def get_by_dedup_key(self, db: Session, dedup_key: str) -> Optional[Video]:
        return db.scalars(select(Video).where(Video.dedup_key == dedup_key)).first()

    def list_filtered(
        self,
        db: Session,
        category: Optional[str] = None,
        traffic_type: Optional[str] = None,
        job_id: Optional[str] = None,
        video_ids: Optional[Sequence[int]] = None,
    ) -> list[Video]:
        stmt = select(Video)
        if category:
            stmt = stmt.where(Video.vertical_category == category)
        if traffic_type:
            stmt = stmt.where(Video.traffic_type == traffic_type)
        if job_id:
            stmt = stmt.where(Video.last_job_id == job_id)
        if video_ids is not None:
            if not video_ids:
                return []
            stmt = stmt.where(Video.id.in_(list(video_ids)))
        return list(db.scalars(stmt).all())

    def list_siblings_by_entity(
        self, db: Session, entity_id: int, exclude_video_id: Optional[int] = None
    ) -> list[Video]:
        stmt = select(Video).where(Video.promoted_entity_id == entity_id)
        if exclude_video_id is not None:
            stmt = stmt.where(Video.id != exclude_video_id)
        return list(db.scalars(stmt).all())

    def list_watch_72h_candidates(self, db: Session, fallback_limit: int = 5) -> list[Video]:
        watched = list(db.scalars(select(Video).where(Video.watch_72h_active.is_(True))).all())
        if watched:
            return watched
        return list(
            db.scalars(
                select(Video)
                .where(Video.traffic_type == "organic_viral")
                .order_by(Video.collected_at.desc())
                .limit(fallback_limit)
            ).all()
        )


class ViralEvaluationRepo(BaseRepo[ViralEvaluation]):
    def __init__(self) -> None:
        super().__init__(ViralEvaluation)

    def get_by_video_id(self, db: Session, video_id: int) -> Optional[ViralEvaluation]:
        return db.scalars(select(ViralEvaluation).where(ViralEvaluation.video_id == video_id)).first()

    def map_by_video_id(self, db: Session) -> dict[int, ViralEvaluation]:
        return {e.video_id: e for e in self.list_all(db)}


class VideoAnalysisRepo(BaseRepo[VideoAnalysis]):
    def __init__(self) -> None:
        super().__init__(VideoAnalysis)

    def get_by_video_id(self, db: Session, video_id: int) -> Optional[VideoAnalysis]:
        return db.scalars(select(VideoAnalysis).where(VideoAnalysis.video_id == video_id)).first()

    def map_by_video_id(self, db: Session) -> dict[int, VideoAnalysis]:
        return {a.video_id: a for a in self.list_all(db)}


class VideoSegmentRepo(BaseRepo[VideoSegment]):
    def __init__(self) -> None:
        super().__init__(VideoSegment)

    def list_by_video_id(self, db: Session, video_id: int) -> list[VideoSegment]:
        return list(
            db.scalars(
                select(VideoSegment)
                .where(VideoSegment.video_id == video_id)
                .order_by(VideoSegment.seq_order.asc())
            ).all()
        )

    def clear_by_video_id(self, db: Session, video_id: int) -> None:
        for seg in self.list_by_video_id(db, video_id):
            db.delete(seg)


class VideoSnapshotRepo(BaseRepo[VideoMetricSnapshot]):
    def __init__(self) -> None:
        super().__init__(VideoMetricSnapshot)

    def list_by_video_id(self, db: Session, video_id: int) -> list[VideoMetricSnapshot]:
        return list(
            db.scalars(
                select(VideoMetricSnapshot)
                .where(VideoMetricSnapshot.video_id == video_id)
                .order_by(VideoMetricSnapshot.captured_at.asc())
            ).all()
        )


video_repo = VideoRepo()
viral_eval_repo = ViralEvaluationRepo()
video_analysis_repo = VideoAnalysisRepo()
video_segment_repo = VideoSegmentRepo()
video_snapshot_repo = VideoSnapshotRepo()
