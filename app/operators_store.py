from __future__ import annotations

import hashlib
import logging
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

_db_path: str = ""

_CREATE_OPERATORS = """
CREATE TABLE IF NOT EXISTS operators (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    name          TEXT,
    role          TEXT NOT NULL DEFAULT 'operator',
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
)
"""

_CREATE_SESSIONS = """
CREATE TABLE IF NOT EXISTS operator_sessions (
    token       TEXT PRIMARY KEY,
    operator_id INTEGER NOT NULL,
    expires_at  TEXT NOT NULL
)
"""


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(_db_path)
    c.row_factory = sqlite3.Row
    return c


def _hash_password(password: str) -> str:
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100_000)
    return salt.hex() + ":" + key.hex()


def _verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, key_hex = stored.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100_000)
        return key.hex() == key_hex
    except Exception:
        return False


def init(db_path: str) -> None:
    global _db_path
    _db_path = db_path
    with _conn() as c:
        c.execute(_CREATE_OPERATORS)
        c.execute(_CREATE_SESSIONS)
        c.execute("CREATE INDEX IF NOT EXISTS idx_op_sessions_op ON operator_sessions(operator_id)")
        # Seed default admin if table is empty
        count = c.execute("SELECT COUNT(*) FROM operators").fetchone()[0]
        if count == 0:
            log.warning("No operators found — creating default admin:admin123. Change immediately!")
            c.execute(
                "INSERT INTO operators (username, name, role, password_hash, created_at) VALUES (?,?,?,?,?)",
                ("admin", "Administrador", "admin", _hash_password("admin123"), _now()),
            )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Operators CRUD ────────────────────────────────────────────────────────────

def list_operators() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT id, username, name, role, created_at FROM operators ORDER BY created_at").fetchall()
    return [dict(r) for r in rows]


def create_operator(username: str, name: str, role: str, password: str) -> dict:
    with _conn() as c:
        c.execute(
            "INSERT INTO operators (username, name, role, password_hash, created_at) VALUES (?,?,?,?,?)",
            (username.strip(), name.strip(), role, _hash_password(password), _now()),
        )
        row = c.execute("SELECT id, username, name, role, created_at FROM operators WHERE username=?", (username,)).fetchone()
    return dict(row)


def update_operator(operator_id: int, *, name: str | None = None, role: str | None = None, password: str | None = None) -> dict | None:
    with _conn() as c:
        if name is not None:
            c.execute("UPDATE operators SET name=? WHERE id=?", (name, operator_id))
        if role is not None:
            c.execute("UPDATE operators SET role=? WHERE id=?", (role, operator_id))
        if password is not None:
            c.execute("UPDATE operators SET password_hash=? WHERE id=?", (_hash_password(password), operator_id))
        row = c.execute("SELECT id, username, name, role, created_at FROM operators WHERE id=?", (operator_id,)).fetchone()
    return dict(row) if row else None


def delete_operator(operator_id: int) -> bool:
    with _conn() as c:
        cur = c.execute("DELETE FROM operators WHERE id=?", (operator_id,))
        c.execute("DELETE FROM operator_sessions WHERE operator_id=?", (operator_id,))
    return cur.rowcount > 0


# ── Sessions ──────────────────────────────────────────────────────────────────

def login(username: str, password: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM operators WHERE username=?", (username.strip(),)).fetchone()
        if not row or not _verify_password(password, row["password_hash"]):
            return None
        token = secrets.token_urlsafe(32)
        expires_at = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
        c.execute("INSERT INTO operator_sessions (token, operator_id, expires_at) VALUES (?,?,?)", (token, row["id"], expires_at))
    return {
        "token": token,
        "id": row["id"],
        "username": row["username"],
        "name": row["name"],
        "role": row["role"],
    }


def verify_token(token: str) -> dict | None:
    """Return operator dict if token is valid and not expired, else None."""
    with _conn() as c:
        row = c.execute(
            "SELECT s.token, s.expires_at, o.id, o.username, o.name, o.role "
            "FROM operator_sessions s JOIN operators o ON o.id = s.operator_id "
            "WHERE s.token=?",
            (token,),
        ).fetchone()
        if not row:
            return None
        if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
            c.execute("DELETE FROM operator_sessions WHERE token=?", (token,))
            return None
    return {"id": row["id"], "username": row["username"], "name": row["name"], "role": row["role"]}


def logout(token: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM operator_sessions WHERE token=?", (token,))
