from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone

logger = logging.getLogger("italo.payment_generated")


def _now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _db_path() -> str:
    from app.config import SESSION_DB_PATH
    return SESSION_DB_PATH


def ensure_table() -> None:
    try:
        conn = sqlite3.connect(_db_path())
        conn.execute("""
            CREATE TABLE IF NOT EXISTS payment_generated (
                id                  TEXT PRIMARY KEY,
                generated_at        TEXT NOT NULL,
                session_id          TEXT,   -- e.g. sbot-web-person-587 | italo-wa-5511999...
                person_id           INTEGER,
                person_name         TEXT,
                event_title         TEXT,
                account_receive_ids TEXT,   -- JSON array e.g. [123, 456]
                method              TEXT,   -- 'pix' | 'boleto'
                amount              REAL,
                gateway_ref         TEXT,   -- audit: partial PIX code or boleto barcode
                status              TEXT DEFAULT 'pending',  -- 'pending' | 'confirmed'
                confirmed_at        TEXT,
                webhook_id          TEXT    -- FK → payment_webhooks.id when matched
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pg_person ON payment_generated(person_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pg_status ON payment_generated(status)")
        conn.commit()
        conn.close()
    except Exception as exc:
        logger.warning("ensure_table failed: %s", exc)


def record(
    person_id: int | None,
    person_name: str,
    event_title: str,
    account_receive_ids: list[int],
    method: str,
    amount: float,
    gateway_ref: str = "",
    session_id: str = "",
) -> str:
    """
    Insert one row per payment generation event.
    Always inserts — never updates — so multiple PIX/boletos for the same
    accountReceiveIds are all captured, enabling retry-count analysis.
    """
    row_id = uuid.uuid4().hex[:12]
    try:
        conn = sqlite3.connect(_db_path())
        conn.execute("""
            INSERT INTO payment_generated
                (id, generated_at, session_id, person_id, person_name, event_title,
                 account_receive_ids, method, amount, gateway_ref)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            row_id,
            _now(),
            session_id,
            person_id,
            person_name,
            event_title,
            json.dumps(account_receive_ids),
            method,
            amount,
            gateway_ref[:120] if gateway_ref else "",
        ))
        conn.commit()
        conn.close()
        logger.info(
            "payment_generated | id=%s session=%s method=%s amount=%.2f person_id=%s ar_ids=%s",
            row_id, session_id, method, amount, person_id, account_receive_ids,
        )
    except Exception as exc:
        logger.warning("record failed: %s", exc)
    return row_id


def try_link(
    webhook_id: str,
    account_receive_id: int | None,
    person_id: int | None,
    amount: float | None,
) -> int:
    """
    Mark all matching pending generated payments as confirmed.

    Primary match (exact):  account_receive_id ∈ account_receive_ids JSON array.
    Fallback match:         person_id + amount within ±R$0.01, most recent rows.

    All matching rows are updated — so if 3 PIX were generated before payment,
    all 3 become 'confirmed', preserving the retry history.

    Returns the number of rows updated (0 = no match found).
    """
    if not account_receive_id and not person_id:
        return 0

    confirmed_at = _now()
    try:
        conn = sqlite3.connect(_db_path())

        # ── Primary: exact accountReceiveId overlap via json_each ─────────────
        if account_receive_id is not None:
            rows = conn.execute("""
                SELECT id FROM payment_generated
                WHERE status = 'pending'
                  AND EXISTS (
                      SELECT 1 FROM json_each(account_receive_ids) WHERE value = ?
                  )
            """, (account_receive_id,)).fetchall()

            if rows:
                ids = [r[0] for r in rows]
                conn.executemany("""
                    UPDATE payment_generated
                       SET status = 'confirmed', confirmed_at = ?, webhook_id = ?
                     WHERE id = ?
                """, [(confirmed_at, webhook_id, row_id) for row_id in ids])
                conn.commit()
                conn.close()
                logger.info(
                    "try_link | confirmed %d row(s) via ar_id=%s webhook=%s",
                    len(ids), account_receive_id, webhook_id,
                )
                return len(ids)

        # ── Fallback: person_id + amount ──────────────────────────────────────
        if person_id is not None and amount is not None:
            rows = conn.execute("""
                SELECT id FROM payment_generated
                WHERE status = 'pending'
                  AND person_id = ?
                  AND ABS(amount - ?) < 0.01
                ORDER BY generated_at DESC
                LIMIT 20
            """, (person_id, amount)).fetchall()

            if rows:
                ids = [r[0] for r in rows]
                conn.executemany("""
                    UPDATE payment_generated
                       SET status = 'confirmed', confirmed_at = ?, webhook_id = ?
                     WHERE id = ?
                """, [(confirmed_at, webhook_id, row_id) for row_id in ids])
                conn.commit()
                logger.info(
                    "try_link | confirmed %d row(s) via person_id=%s amount=%.2f webhook=%s",
                    len(ids), person_id, amount, webhook_id,
                )
                conn.close()
                return len(ids)

        conn.close()
        logger.info("try_link | no match for ar_id=%s person_id=%s webhook=%s",
                    account_receive_id, person_id, webhook_id)
        return 0

    except Exception as exc:
        logger.warning("try_link failed: %s", exc)
        return 0


def query(
    limit: int = 200,
    status: str | None = None,
    person_id: int | None = None,
    method: str | None = None,
) -> list[dict]:
    try:
        conn = sqlite3.connect(_db_path())
        conn.row_factory = sqlite3.Row
        q = "SELECT * FROM payment_generated WHERE 1=1"
        params: list = []
        if status:
            q += " AND status = ?"
            params.append(status)
        if person_id is not None:
            q += " AND person_id = ?"
            params.append(person_id)
        if method:
            q += " AND method = ?"
            params.append(method)
        q += " ORDER BY generated_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(q, params).fetchall()
        conn.close()
        result = []
        for row in rows:
            r = dict(row)
            if r.get("account_receive_ids"):
                try:
                    r["account_receive_ids"] = json.loads(r["account_receive_ids"])
                except Exception:
                    pass
            result.append(r)
        return result
    except Exception as exc:
        logger.warning("query failed: %s", exc)
        return []
