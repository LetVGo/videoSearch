from __future__ import annotations

from contextlib import contextmanager
from typing import Generator

from sqlalchemy import event, text
from sqlmodel import Session, SQLModel, create_engine

from videosearch.config import settings
from videosearch.db import models  # noqa: F401 - ensure all 9 tables are registered


def _build_engine():
    db_url = settings.resolved_database_url
    connect_args = {"check_same_thread": False} if db_url.startswith("sqlite") else {}
    eng = create_engine(db_url, echo=False, connect_args=connect_args)

    if db_url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

    return eng


engine = _build_engine()


FTS5_DDL = """
CREATE VIRTUAL TABLE IF NOT EXISTS videos_fts USING fts5(
    video_id UNINDEXED,
    title,
    description,
    summary_overview,
    transcript_full_text,
    viral_formula,
    entity_name
);
"""


def _ensure_sqlite_column_migrations(conn) -> None:
    """Idempotently add newly introduced columns to existing SQLite tables without dropping data."""
    existing_cols = {
        row[1] for row in conn.execute(text("PRAGMA table_info(video_assets)")).fetchall()
    }
    additions = [
        ("audit_status", "TEXT NOT NULL DEFAULT 'approved'"),
        ("audit_reason", "TEXT"),
        ("detected_angle", "TEXT"),
        ("subject_bbox_json", "TEXT"),
        ("clean_cutout_rel_path", "TEXT"),
        ("transparent_png_rel_path", "TEXT"),
    ]
    for col_name, col_ddl in additions:
        if col_name not in existing_cols:
            conn.execute(text(f"ALTER TABLE video_assets ADD COLUMN {col_name} {col_ddl}"))


def init_db(target_engine=None) -> None:
    """Create all 9 SQLModel tables, apply safe column migrations, and initialize SQLite FTS5 virtual table."""
    eng = target_engine or engine
    SQLModel.metadata.create_all(eng)
    if str(eng.url).startswith("sqlite"):
        with eng.begin() as conn:
            _ensure_sqlite_column_migrations(conn)
            conn.execute(text(FTS5_DDL))


def sync_video_fts(session: Session, video_id: int) -> None:
    """Upsert full-text search index row for a single video."""
    bind = session.get_bind()
    if not str(bind.url).startswith("sqlite"):
        return
    session.exec(text(FTS5_DDL))
    video = session.get(models.Video, video_id)
    if not video:
        return
    analysis = session.exec(
        text("SELECT summary_overview, transcript_full_text, viral_formula FROM video_analyses WHERE video_id = :vid")
        .bindparams(vid=video_id)
    ).first()
    entity_name = ""
    if video.promoted_entity_id:
        ent = session.get(models.PromotedEntity, video.promoted_entity_id)
        if ent:
            entity_name = f"{ent.canonical_name} {ent.brand_or_developer or ''} {ent.model_or_bundle_id or ''}"

    session.exec(text("DELETE FROM videos_fts WHERE video_id = :vid").bindparams(vid=video_id))
    session.exec(
        text(
            """
            INSERT INTO videos_fts (
                video_id, title, description, summary_overview, transcript_full_text, viral_formula, entity_name
            ) VALUES (
                :vid, :title, :desc, :summary, :transcript, :formula, :entity
            )
            """
        ).bindparams(
            vid=video_id,
            title=video.title or "",
            desc=video.description or "",
            summary=(analysis[0] if analysis and analysis[0] else ""),
            transcript=(analysis[1] if analysis and analysis[1] else ""),
            formula=(analysis[2] if analysis and analysis[2] else ""),
            entity=entity_name,
        )
    )


def search_video_ids_fts(session: Session, query: str, limit: int = 50) -> list[int]:
    """Perform FTS5 full-text search across title, transcript, breakdown, and product entity."""
    q = query.strip()
    if not q:
        return []
    safe_tokens = [tok.replace('"', "") for tok in q.split() if tok.strip()]
    fts_expr = " OR ".join(f'"{tok}"*' for tok in safe_tokens)
    rows = session.exec(
        text("SELECT video_id FROM videos_fts WHERE videos_fts MATCH :q LIMIT :lim").bindparams(
            q=fts_expr, lim=limit
        )
    ).all()
    return [int(r[0]) for r in rows]


@contextmanager
def get_session() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session
