from __future__ import annotations

from typing import Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from videosearch.entities.entity import Creator, PromotedEntity
from videosearch.entities.video import VideoAsset
from videosearch.repositories.base import BaseRepo


class CreatorRepo(BaseRepo[Creator]):
    def __init__(self) -> None:
        super().__init__(Creator)

    def get_by_platform_id(self, db: Session, platform: str, platform_creator_id: str) -> Optional[Creator]:
        return db.scalars(
            select(Creator).where(
                Creator.platform == platform,
                Creator.platform_creator_id == platform_creator_id,
            )
        ).first()


class PromotedEntityRepo(BaseRepo[PromotedEntity]):
    def __init__(self) -> None:
        super().__init__(PromotedEntity)

    def get_by_key(self, db: Session, entity_key: str) -> Optional[PromotedEntity]:
        return db.scalars(select(PromotedEntity).where(PromotedEntity.entity_key == entity_key)).first()

    def list_by_kind(self, db: Session, entity_kind: str) -> list[PromotedEntity]:
        return list(db.scalars(select(PromotedEntity).where(PromotedEntity.entity_kind == entity_kind)).all())

    def map_by_id(self, db: Session) -> dict[int, PromotedEntity]:
        return {e.id: e for e in self.list_all(db) if e.id is not None}


class VideoAssetRepo(BaseRepo[VideoAsset]):
    def __init__(self) -> None:
        super().__init__(VideoAsset)

    def list_by_video_id(
        self,
        db: Session,
        video_id: int,
        asset_types: Optional[Sequence[str]] = None,
        order_by_sharpness: bool = False,
    ) -> list[VideoAsset]:
        stmt = select(VideoAsset).where(VideoAsset.video_id == video_id)
        if asset_types:
            stmt = stmt.where(VideoAsset.asset_type.in_(list(asset_types)))
        if order_by_sharpness:
            stmt = stmt.order_by(VideoAsset.sharpness_score.desc())
        else:
            stmt = stmt.order_by(VideoAsset.id.asc())
        return list(db.scalars(stmt).all())

    def list_by_video_ids(
        self,
        db: Session,
        video_ids: Sequence[int],
        asset_type: Optional[str] = None,
    ) -> list[VideoAsset]:
        if not video_ids:
            return []
        stmt = select(VideoAsset).where(VideoAsset.video_id.in_(list(video_ids)))
        if asset_type:
            stmt = stmt.where(VideoAsset.asset_type == asset_type)
        stmt = stmt.order_by(VideoAsset.sharpness_score.desc())
        return list(db.scalars(stmt).all())

    def list_by_entity_id(self, db: Session, entity_id: int) -> list[VideoAsset]:
        return list(
            db.scalars(
                select(VideoAsset).where(VideoAsset.entity_id == entity_id).order_by(VideoAsset.id.asc())
            ).all()
        )


creator_repo = CreatorRepo()
promoted_entity_repo = PromotedEntityRepo()
video_asset_repo = VideoAssetRepo()
