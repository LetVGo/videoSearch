from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session


def rebuild_fts_row(
    db: Session,
    video_id: int,
    title: str,
    description: str,
    entity_name: str,
    transcript_text: str,
    viral_formula: str,
) -> None:
    """Single-table FTS5 index row upsert (no cross-table business logic; caller passes fields)."""
    bind = db.get_bind()
    if not str(bind.url).startswith("sqlite"):
        return
    db.execute(text("DELETE FROM videos_fts WHERE video_id = :vid"), {"vid": video_id})
    db.execute(
        text(
            """
            INSERT INTO videos_fts (video_id, title, description, entity_name, transcript_text, viral_formula)
            VALUES (:vid, :title, :desc, :ent, :trans, :form)
            """
        ),
        {
            "vid": video_id,
            "title": title or "",
            "desc": description or "",
            "ent": entity_name or "",
            "trans": transcript_text or "",
            "form": viral_formula or "",
        },
    )


def query_fts_video_ids(db: Session, query: str, limit: int = 50) -> list[int]:
    bind = db.get_bind()
    if not query.strip() or not str(bind.url).startswith("sqlite"):
        return []
    safe_tokens = [tok.replace('"', "") for tok in query.strip().split() if tok.strip()]
    if not safe_tokens:
        return []
    fts_expr = " OR ".join(f'"{tok}"*' for tok in safe_tokens)
    rows = db.execute(
        text("SELECT video_id FROM videos_fts WHERE videos_fts MATCH :q LIMIT :lim"),
        {"q": fts_expr, "lim": limit},
    ).fetchall()
    return [int(r[0]) for r in rows]
