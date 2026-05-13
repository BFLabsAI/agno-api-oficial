"""
Session pause registry — tracks which WhatsApp phones have AI paused (human takeover).

No circular imports: both whatsapp_bridge and admin_router import this module.
whatsapp_api.py calls set_bridge() after bridge creation.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("italo.pause")

_paused: set[str] = set()
_bridge: Any = None  # set by whatsapp_api after bridge creation

AUTO_RESUME_HOURS: float = 3.0  # auto-resume after this many hours if no new user reply


# ── bridge reference ─────────────────────────────────────────────────────────

def set_bridge(b: Any) -> None:
    global _bridge
    _bridge = b


def _evict(phone: str) -> None:
    """Evict agent from in-memory pool so it re-reads DB (with injected messages)."""
    if _bridge:
        try:
            _bridge._runtime.evict(phone)
        except Exception as exc:
            logger.warning("evict failed for %s: %s", phone, exc)


# ── pause state ───────────────────────────────────────────────────────────────

def pause(phone: str) -> None:
    _paused.add(phone)
    _db_set(phone, True)
    logger.info("AI paused for %s", phone)


def resume(phone: str) -> None:
    _paused.discard(phone)
    _db_set(phone, False)
    _evict(phone)
    logger.info("AI resumed for %s", phone)


def is_paused(phone: str) -> bool:
    return phone in _paused


def list_paused() -> list[str]:
    return list(_paused)


def get_paused_with_timestamps() -> list[dict]:
    """Return [{phone, paused_at}] for all currently-paused sessions."""
    try:
        conn = _db_conn()
        if not conn:
            return []
        rows = conn.execute(
            "SELECT phone, paused_at FROM paused_sessions WHERE paused = 1"
        ).fetchall()
        conn.close()
        return [{"phone": r[0], "paused_at": r[1]} for r in rows]
    except Exception as exc:
        logger.warning("get_paused_with_timestamps: %s", exc)
        return []


# ── agno session injection ────────────────────────────────────────────────────

def inject_assistant_message(phone: str, content: str, db_path: str) -> None:
    """
    Insert a synthetic assistant run into agno_sessions.runs for `phone`.
    Agno loads the last N runs as history — this makes admin messages part of context.
    After injecting, evict the agent from pool so it re-reads from DB.
    """
    try:
        p = Path(db_path)
        if not p.exists():
            return
        conn = sqlite3.connect(str(p))
        conn.row_factory = sqlite3.Row

        row = conn.execute(
            "SELECT session_id, agent_id, agent_name, runs FROM agno_sessions "
            "WHERE session_id LIKE ? ORDER BY updated_at DESC LIMIT 1",
            (f"%-wa-{phone}",),
        ).fetchone()

        if not row:
            conn.close()
            return

        session_id = row["session_id"]
        agent_id = row["agent_id"] or "italo-itarget-agent"
        agent_name = row["agent_name"] or "Ítalo"

        # Decode — agno double-encodes: JSON.parse → str → JSON.parse → list
        raw = row["runs"]
        val = json.loads(raw) if isinstance(raw, str) else raw
        if isinstance(val, str):
            val = json.loads(val)
        runs: list = val if isinstance(val, list) else []

        now_ts = int(time.time())
        synthetic_run = {
            "run_id": str(uuid.uuid4()),
            "agent_id": agent_id,
            "agent_name": agent_name,
            "session_id": session_id,
            "content": content,
            "content_type": "text",
            "reasoning_content": None,
            "model_provider_data": None,
            "model": None,
            "model_provider": None,
            "session_state": {},
            "created_at": now_ts,
            "updated_at": now_ts,
            "status": "success",
            "metrics": None,
            "input": "[Admin takeover message]",
            "messages": [
                {
                    "id": str(uuid.uuid4()),
                    "content": content,
                    "reasoning_content": None,
                    "from_history": False,
                    "stop_after_tool_call": False,
                    "role": "assistant",
                    "provider_data": None,
                    "metrics": None,
                    "created_at": now_ts,
                }
            ],
            "tools": [],
        }

        runs.append(synthetic_run)

        # Re-encode to match agno's double-encoded format
        encoded = json.dumps(json.dumps(runs))
        conn.execute(
            "UPDATE agno_sessions SET runs = ?, updated_at = ? WHERE session_id = ?",
            (encoded, now_ts, session_id),
        )
        conn.commit()
        conn.close()

        _evict(phone)
        logger.info("injected admin message into session %s", session_id)

    except Exception as exc:
        logger.error("inject_assistant_message: %s", exc)


# ── SQLite persistence ────────────────────────────────────────────────────────

_DDL = """
CREATE TABLE IF NOT EXISTS paused_sessions (
    phone TEXT PRIMARY KEY,
    paused INTEGER NOT NULL DEFAULT 1,
    paused_at TEXT,
    updated_at TEXT NOT NULL
);
"""

# Migration: add paused_at if missing (idempotent)
_MIGRATE = "ALTER TABLE paused_sessions ADD COLUMN paused_at TEXT"


def _db_path() -> str | None:
    try:
        from app.config import SESSION_DB_PATH
        return SESSION_DB_PATH
    except Exception:
        return None


def _db_conn() -> sqlite3.Connection | None:
    p = _db_path()
    if not p:
        return None
    path = Path(p)
    if not path.exists():
        return None
    conn = sqlite3.connect(str(path))
    conn.executescript(_DDL)
    conn.commit()
    # add paused_at column if not present (migration)
    try:
        conn.execute(_MIGRATE)
        conn.commit()
    except sqlite3.OperationalError:
        pass  # column already exists
    return conn


def _db_set(phone: str, paused: bool) -> None:
    try:
        conn = _db_conn()
        if not conn:
            return
        now = datetime.now(timezone.utc).isoformat()
        paused_at = now if paused else None
        conn.execute(
            "INSERT INTO paused_sessions (phone, paused, paused_at, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(phone) DO UPDATE SET "
            "paused=excluded.paused, paused_at=excluded.paused_at, updated_at=excluded.updated_at",
            (phone, 1 if paused else 0, paused_at, now),
        )
        conn.commit()
        conn.close()
    except Exception as exc:
        logger.warning("_db_set: %s", exc)


def load_from_db() -> None:
    """Reload persisted paused phones on startup."""
    try:
        conn = _db_conn()
        if not conn:
            return
        rows = conn.execute("SELECT phone FROM paused_sessions WHERE paused = 1").fetchall()
        for (phone,) in rows:
            _paused.add(phone)
        conn.close()
        if _paused:
            logger.info("loaded %d paused sessions from DB", len(_paused))
    except Exception as exc:
        logger.warning("load_from_db: %s", exc)


load_from_db()
