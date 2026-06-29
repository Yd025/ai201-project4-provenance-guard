import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).parent / "provenance_guard.db"


def init_db():
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS submissions (
                content_id TEXT PRIMARY KEY,
                creator_id TEXT NOT NULL,
                text TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                attribution TEXT NOT NULL,
                confidence REAL NOT NULL,
                llm_score REAL NOT NULL,
                stylo_score REAL NOT NULL,
                clamped INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'classified',
                appeal_reasoning TEXT,
                label TEXT NOT NULL
            )
            """
        )


@contextmanager
def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def save_submission(
    content_id,
    creator_id,
    text,
    attribution,
    confidence,
    llm_score,
    stylo_score,
    clamped,
    label,
):
    timestamp = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO submissions (
                content_id, creator_id, text, timestamp, attribution,
                confidence, llm_score, stylo_score, clamped, status, label
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'classified', ?)
            """,
            (
                content_id,
                creator_id,
                text,
                timestamp,
                attribution,
                confidence,
                llm_score,
                stylo_score,
                1 if clamped else 0,
                label,
            ),
        )
    return timestamp


def get_submission(content_id):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM submissions WHERE content_id = ?",
            (content_id,),
        ).fetchone()
    return dict(row) if row else None


def update_appeal(content_id, appeal_reasoning):
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE submissions
            SET status = 'under_review', appeal_reasoning = ?
            WHERE content_id = ?
            """,
            (appeal_reasoning, content_id),
        )


def get_log_entries(limit=50):
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT content_id, creator_id, timestamp, attribution, confidence,
                   llm_score, stylo_score, clamped, status, appeal_reasoning, label
            FROM submissions
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]
