from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from videosearch.entities.job import CollectionJob
from videosearch.repositories.base import BaseRepo


class CollectionJobRepo(BaseRepo[CollectionJob]):
    def __init__(self) -> None:
        super().__init__(CollectionJob)

    def list_recent(self, db: Session, limit: int = 15) -> list[CollectionJob]:
        return list(
            db.scalars(
                select(CollectionJob).order_by(CollectionJob.created_at.desc()).limit(limit)
            ).all()
        )


job_repo = CollectionJobRepo()
