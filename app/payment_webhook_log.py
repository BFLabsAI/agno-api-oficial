from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone

logger = logging.getLogger("italo.payment_webhook")


def _now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _db_path() -> str:
    from app.config import SESSION_DB_PATH
    return SESSION_DB_PATH


def ensure_table() -> None:
    try:
        conn = sqlite3.connect(_db_path())
        conn.execute("""
            CREATE TABLE IF NOT EXISTS payment_webhooks (
                id           TEXT PRIMARY KEY,
                received_at  TEXT NOT NULL,
                phone_raw    TEXT,
                phone_norm   TEXT,
                payload      TEXT,
                status       TEXT,
                error        TEXT,
                wa_response  TEXT
            )
        """)
        conn.commit()
        conn.close()
    except Exception as exc:
        logger.warning("ensure_table failed: %s", exc)


def save(
    phone_raw: str,
    phone_norm: str,
    payload: dict,
    status: str,           # "sent" | "error" | "auth_failed" | "invalid_phone"
    error: str | None = None,
    wa_response: dict | None = None,
) -> str:
    row_id = uuid.uuid4().hex[:12]
    try:
        conn = sqlite3.connect(_db_path())
        conn.execute("""
            INSERT INTO payment_webhooks
                (id, received_at, phone_raw, phone_norm, payload, status, error, wa_response)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            row_id,
            _now(),
            phone_raw,
            phone_norm,
            json.dumps(payload, ensure_ascii=False),
            status,
            error,
            json.dumps(wa_response, ensure_ascii=False) if wa_response else None,
        ))
        conn.commit()
        conn.close()
    except Exception as exc:
        logger.warning("save failed: %s", exc)
    return row_id


def query(limit: int = 100, status: str | None = None) -> list[dict]:
    try:
        conn = sqlite3.connect(_db_path())
        conn.row_factory = sqlite3.Row
        q = "SELECT * FROM payment_webhooks"
        params: list = []
        if status:
            q += " WHERE status = ?"
            params.append(status)
        q += " ORDER BY received_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(q, params).fetchall()
        conn.close()
        result = []
        for row in rows:
            r = dict(row)
            for field in ("payload", "wa_response"):
                if r.get(field):
                    try:
                        r[field] = json.loads(r[field])
                    except Exception:
                        pass
            result.append(r)
        return result
    except Exception as exc:
        logger.warning("query failed: %s", exc)
        return []
