"""Persistent store for quick-reply snippets used in the admin dashboard."""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger("italo.quick_replies")

_DB_PATH: Path | None = None


def init(db_path: str) -> None:
    global _DB_PATH
    _DB_PATH = Path(db_path)
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS quick_replies (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            title      TEXT NOT NULL,
            body       TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()


def list_all() -> list[dict]:
    if not _DB_PATH or not _DB_PATH.exists():
        return []
    try:
        conn = sqlite3.connect(str(_DB_PATH))
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, title, body, created_at, updated_at FROM quick_replies ORDER BY title ASC"
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error("quick_replies_store.list_all: %s", exc)
        return []


def create(title: str, body: str) -> dict:
    if not _DB_PATH:
        raise RuntimeError("quick_replies_store not initialised")
    now = datetime.now(timezone.utc).isoformat()
    try:
        conn = sqlite3.connect(str(_DB_PATH))
        conn.row_factory = sqlite3.Row
        cur = conn.execute(
            "INSERT INTO quick_replies (title, body, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (title, body, now, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id, title, body, created_at, updated_at FROM quick_replies WHERE id = ?",
            (cur.lastrowid,),
        ).fetchone()
        conn.close()
        return dict(row)
    except Exception as exc:
        logger.error("quick_replies_store.create: %s", exc)
        raise


def delete(id: int) -> bool:
    if not _DB_PATH or not _DB_PATH.exists():
        return False
    try:
        conn = sqlite3.connect(str(_DB_PATH))
        cur = conn.execute("DELETE FROM quick_replies WHERE id = ?", (id,))
        conn.commit()
        conn.close()
        return cur.rowcount > 0
    except Exception as exc:
        logger.error("quick_replies_store.delete: %s", exc)
        return False
