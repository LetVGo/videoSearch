from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from videosearch.core.config import settings


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Authoritative SQLAlchemy 2.0 Declarative Base (Xinying Engine convention)."""


_ENGINE_CACHE: dict[str, Engine] = {}


def get_engine(db_url: str | None = None) -> Engine:
    url = db_url or settings.resolved_database_url
    if url in _ENGINE_CACHE:
        return _ENGINE_CACHE[url]

    is_sqlite = url.startswith("sqlite")
    connect_args: dict[str, Any] = {"check_same_thread": False, "timeout": 15} if is_sqlite else {}
    eng = create_engine(url, echo=False, connect_args=connect_args, future=True)

    if is_sqlite:
        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

    _ENGINE_CACHE[url] = eng
    return eng


def create_session(db_url: str | None = None) -> Session:
    eng = get_engine(db_url)
    factory = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    return factory()


def init_db(db_url: str | None = None) -> Engine:
    """Ensure all 9 registered SQLAlchemy ORM tables, additive columns, and SQLite FTS5 index exist."""
    import videosearch.entities  # noqa: F401  Trigger explicit ORM entity registration

    eng = get_engine(db_url)
    Base.metadata.create_all(eng)
    url = db_url or settings.resolved_database_url
    if url.startswith("sqlite"):
        _apply_sqlite_column_migrations(eng)
        _ensure_sqlite_fts5(eng)
    return eng


def _apply_sqlite_column_migrations(eng: Engine) -> None:
    """Idempotent additive schema upgrades so existing local SQLite databases upgrade cleanly."""
    migrations: list[tuple[str, str, str]] = [
        ("collection_jobs", "progress_stage", "TEXT DEFAULT 'idle'"),
        ("collection_jobs", "events_log_json", "TEXT DEFAULT '[]'"),
        ("video_assets", "audit_status", "TEXT DEFAULT 'approved'"),
        ("video_assets", "audit_reason", "TEXT"),
        ("video_assets", "detected_angle", "TEXT"),
        ("video_assets", "subject_bbox_json", "TEXT"),
        ("video_assets", "clean_cutout_rel_path", "TEXT"),
        ("video_assets", "transparent_png_rel_path", "TEXT"),
        ("video_analyses", "ocr_raw_json", "TEXT DEFAULT '[]'"),
    ]
    with eng.begin() as conn:
        for table_name, col_name, col_type in migrations:
            existing_cols = {
                str(row[1])
                for row in conn.execute(text(f"PRAGMA table_info({table_name});")).fetchall()
            }
            if existing_cols and col_name not in existing_cols:
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type};"))


def _ensure_sqlite_fts5(eng: Engine) -> None:
    expected_cols = {"video_id", "title", "description", "entity_name", "transcript_text", "viral_formula"}
    with eng.begin() as conn:
        existing_cols = {
            str(row[1]) for row in conn.execute(text("PRAGMA table_info(videos_fts);")).fetchall()
        }
        needs_repopulate = False
        if existing_cols and existing_cols != expected_cols:
            conn.execute(text("DROP TABLE IF EXISTS videos_fts;"))
            needs_repopulate = True
        elif not existing_cols:
            needs_repopulate = True

        conn.execute(
            text(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS videos_fts USING fts5(
                    video_id UNINDEXED,
                    title,
                    description,
                    entity_name,
                    transcript_text,
                    viral_formula
                );
                """
            )
        )
        if needs_repopulate:
            conn.execute(
                text(
                    """
                    INSERT INTO videos_fts (video_id, title, description, entity_name, transcript_text, viral_formula)
                    SELECT
                        v.id,
                        COALESCE(v.title, ''),
                        COALESCE(v.description, ''),
                        COALESCE(pe.canonical_name, ''),
                        COALESCE(va.transcript_full_text, ''),
                        COALESCE(va.viral_formula, '')
                    FROM videos v
                    LEFT JOIN promoted_entities pe ON pe.id = v.promoted_entity_id
                    LEFT JOIN video_analyses va ON va.video_id = v.id;
                    """
                )
            )
