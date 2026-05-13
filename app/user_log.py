from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone

logger = logging.getLogger("italo.user_log")


def _now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _db_path() -> str:
    from app.config import SESSION_DB_PATH
    return SESSION_DB_PATH


def ensure_table() -> None:
    try:
        conn = sqlite3.connect(_db_path())
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users_sbot (
                id               TEXT PRIMARY KEY,
                person_id        INTEGER UNIQUE,
                name             TEXT,
                first_name       TEXT,
                phone            TEXT,
                session_id       TEXT,
                financial_status TEXT,
                persona_id       INTEGER,
                photo_url        TEXT,
                full_payload     TEXT,
                auth_user        INTEGER DEFAULT 1,
                created_at       TEXT NOT NULL,
                updated_at       TEXT NOT NULL
            )
        """)
        # Migrate existing tables that don't have photo_url yet
        try:
            conn.execute("ALTER TABLE users_sbot ADD COLUMN photo_url TEXT")
        except Exception:
            pass  # column already exists
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_phone     ON users_sbot(phone)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_created   ON users_sbot(created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_person_id ON users_sbot(person_id)")
        conn.commit()
        conn.close()
    except Exception as exc:
        logger.warning("ensure_table failed: %s", exc)


def upsert(
    person_id: int | None,
    name: str,
    first_name: str = "",
    phone: str = "",
    session_id: str = "",
    financial_status: str = "",
    persona_id: int | None = None,
    photo_url: str | None = None,
    full_payload: dict | None = None,
    auth_user: bool = True,
) -> str:
    """
    Insert or update a user by person_id.
    On conflict, updates all mutable fields — empty strings don't overwrite existing values.
    Returns the row id.
    """
    now = _now()
    row_id = uuid.uuid4().hex[:12]
    payload_json = json.dumps(full_payload) if full_payload else None
    try:
        conn = sqlite3.connect(_db_path())
        if person_id is not None:
            existing = conn.execute(
                "SELECT id FROM users_sbot WHERE person_id = ?", (person_id,)
            ).fetchone()
            if existing:
                row_id = existing[0]
                conn.execute("""
                    UPDATE users_sbot
                       SET name        = ?,
                           first_name  = COALESCE(NULLIF(?, ''), first_name),
                           phone       = COALESCE(NULLIF(?, ''), phone),
                           session_id  = COALESCE(NULLIF(?, ''), session_id),
                           financial_status = COALESCE(NULLIF(?, ''), financial_status),
                           persona_id  = COALESCE(?, persona_id),
                           photo_url   = COALESCE(?, photo_url),
                           full_payload = COALESCE(?, full_payload),
                           auth_user   = ?,
                           updated_at  = ?
                     WHERE person_id = ?
                """, (name, first_name, phone, session_id, financial_status,
                      persona_id, photo_url, payload_json, int(auth_user), now, person_id))
                conn.commit()
                conn.close()
                return row_id

        conn.execute("""
            INSERT INTO users_sbot
                (id, person_id, name, first_name, phone, session_id,
                 financial_status, persona_id, photo_url, full_payload, auth_user, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (row_id, person_id, name, first_name, phone, session_id,
              financial_status, persona_id, photo_url, payload_json, int(auth_user), now, now))
        conn.commit()
        conn.close()
        logger.info("user_log.upsert | person_id=%s name=%s session=%s", person_id, name, session_id)
    except Exception as exc:
        logger.warning("upsert failed: %s", exc)
    return row_id


def query(
    limit: int = 500,
    since_iso: str | None = None,
    until_iso: str | None = None,
) -> list[dict]:
    try:
        conn = sqlite3.connect(_db_path())
        conn.row_factory = sqlite3.Row
        q = "SELECT * FROM users_sbot WHERE 1=1"
        params: list = []
        if since_iso:
            q += " AND created_at >= ?"
            params.append(since_iso)
        if until_iso:
            q += " AND created_at <= ?"
            params.append(until_iso)
        q += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(q, params).fetchall()
        conn.close()
        result = []
        for row in rows:
            r = dict(row)
            if r.get("full_payload"):
                try:
                    r["full_payload"] = json.loads(r["full_payload"])
                except Exception:
                    pass
            r["auth_user"] = bool(r.get("auth_user", 1))
            result.append(r)
        return result
    except Exception as exc:
        logger.warning("query failed: %s", exc)
        return []
