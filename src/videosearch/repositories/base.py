from __future__ import annotations

from typing import Generic, Optional, TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from videosearch.core.database import Base

ModelT = TypeVar("ModelT", bound=Base)


class BaseRepo(Generic[ModelT]):
    """Generic single-entity repository (Xinying Engine convention: zero cross-entity orchestration, zero commit)."""

    def __init__(self, model: type[ModelT]) -> None:
        self.model = model

    def get_by_id(self, db: Session, pk: int | str) -> Optional[ModelT]:
        return db.get(self.model, pk)

    def list_all(self, db: Session) -> list[ModelT]:
        return list(db.scalars(select(self.model)).all())

    def add(self, db: Session, instance: ModelT) -> ModelT:
        db.add(instance)
        return instance

    def delete(self, db: Session, instance: ModelT) -> None:
        db.delete(instance)
