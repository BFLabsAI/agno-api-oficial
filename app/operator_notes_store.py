"""Persistent store for operator notes attached to a session (phone number)."""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger("italo.operator_notes")

_DB_PATH: Path | None = None


def init(db_path: str) -> None:
    global _DB_PATH
    _DB_PATH = Path(db_path)
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS operator_notes (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            note       TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_operator_notes_session_id ON operator_notes (session_id)"
    )
    conn.commit()
    conn.close()


def get_for_session(session_id: str) -> list[dict]:
    if not _DB_PATH or not _DB_PATH.exists():
        return []
    try:
        conn = sqlite3.connect(str(_DB_PATH))
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, session_id, note, created_at, updated_at FROM operator_notes "
            "WHERE session_id = ? ORDER BY created_at ASC",
            (session_id,),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error("operator_notes_store.get_for_session: %s", exc)
        return []


def create(session_id: str, note: str) -> dict:
    if not _DB_PATH:
        raise RuntimeError("operator_notes_store not initialised")
    now = datetime.now(timezone.utc).isoformat()
    try:
        conn = sqlite3.connect(str(_DB_PATH))
        conn.row_factory = sqlite3.Row
        cur = conn.execute(
            "INSERT INTO operator_notes (session_id, note, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (session_id, note, now, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id, session_id, note, created_at, updated_at FROM operator_notes WHERE id = ?",
            (cur.lastrowid,),
        ).fetchone()
        conn.close()
        return dict(row)
    except Exception as exc:
        logger.error("operator_notes_store.create: %s", exc)
        raise


def delete(id: int) -> bool:
    if not _DB_PATH or not _DB_PATH.exists():
        return False
    try:
        conn = sqlite3.connect(str(_DB_PATH))
        cur = conn.execute("DELETE FROM operator_notes WHERE id = ?", (id,))
        conn.commit()
        conn.close()
        return cur.rowcount > 0
    except Exception as exc:
        logger.error("operator_notes_store.delete: %s", exc)
        return False
