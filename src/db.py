"""SQLite storage for users, the active workspace sequence and analysis
history. Parameterised queries only.

Built for many simultaneous users:

* WAL journal mode, so readers never wait for a writer and a writer never
  blocks readers (the default rollback journal locks the whole file).
* A small pool of reusable connections per database file instead of opening
  and closing a connection for every query.
* The schema is created once per process, not on every page rerun.
* ``busy_timeout`` makes concurrent writers queue briefly instead of failing
  with "database is locked".
"""

from __future__ import annotations

import json
import os
import queue
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

DB_PATH = Path(os.environ.get("PROTEINSCOPE_DB", Path(__file__).resolve().parent.parent / "data" / "proteinscope.db"))
POOL_SIZE = int(os.environ.get("PROTEINSCOPE_DB_POOL", "8"))
BUSY_TIMEOUT_MS = 15_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pw_salt BLOB NOT NULL,
    pw_hash BLOB NOT NULL,
    pw_algo TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'Member',
    created_at TEXT NOT NULL,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS workspace (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS analysis_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tool TEXT NOT NULL,
    sequence_name TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    source_urls TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_user ON analysis_history(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_history_user_id ON analysis_history(user_id, id);
"""

_pools: dict[Path, queue.LifoQueue] = {}
_initialised: set[Path] = set()
_lock = threading.Lock()


def now_iso() -> str:
    """UTC timestamp string."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _resolve(path: Path | None) -> Path:
    return Path(path or DB_PATH).resolve()


def _open(p: Path) -> sqlite3.Connection:
    p.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False is safe here: the pool hands a connection to one
    # thread at a time (Streamlit runs every rerun on a fresh thread).
    conn = sqlite3.connect(p, timeout=BUSY_TIMEOUT_MS / 1000, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")  # safe with WAL, far fewer fsyncs
    conn.execute("PRAGMA temp_store = MEMORY")
    return conn


def _pool(p: Path) -> queue.LifoQueue:
    pool = _pools.get(p)
    if pool is None:
        with _lock:
            pool = _pools.setdefault(p, queue.LifoQueue(maxsize=POOL_SIZE))
    return pool


@contextmanager
def connect(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Borrow a pooled connection; commit on success, roll back on error."""
    p = _resolve(path)
    pool = _pool(p)
    try:
        conn = pool.get_nowait()
    except queue.Empty:
        conn = _open(p)
    ok = False
    try:
        yield conn
        conn.commit()
        ok = True
    finally:
        if not ok:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        try:
            pool.put_nowait(conn)
        except queue.Full:
            conn.close()


def close_all() -> None:
    """Close every pooled connection (tests and shutdown)."""
    with _lock:
        for pool in _pools.values():
            while True:
                try:
                    pool.get_nowait().close()
                except queue.Empty:
                    break
        _pools.clear()
        _initialised.clear()


def init_db(path: Path | None = None) -> None:
    """Create tables and migrate older schemas (adds source_urls if missing).

    Runs the DDL once per database file per process; later calls return
    immediately, so it is cheap to call at the top of every page.
    """
    p = _resolve(path)
    if p in _initialised and p.exists():
        return
    with connect(p) as c:
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(analysis_history)")}
        if "source_urls" not in cols:
            c.execute("ALTER TABLE analysis_history ADD COLUMN source_urls TEXT NOT NULL DEFAULT '[]'")
    _initialised.add(p)


# -------------------------------------------------------------------- users
def count_users(path: Path | None = None) -> int:
    """Number of registered users."""
    with connect(path) as c:
        return int(c.execute("SELECT COUNT(*) FROM users").fetchone()[0])


def create_user(full_name: str, username: str, email: str, salt: bytes, pw_hash: bytes, algo: str, role: str, path: Path | None = None) -> int:
    """Insert a user and return the new id."""
    with connect(path) as c:
        cur = c.execute(
            "INSERT INTO users (full_name, username, email, pw_salt, pw_hash, pw_algo, role, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (full_name, username, email, salt, pw_hash, algo, role, now_iso()),
        )
        return int(cur.lastrowid)


def get_user_by_login(login: str, path: Path | None = None) -> sqlite3.Row | None:
    """Look up a user by username or email."""
    with connect(path) as c:
        return c.execute("SELECT * FROM users WHERE username = ? OR email = ?", (login, login)).fetchone()


def get_user(user_id: int, path: Path | None = None) -> sqlite3.Row | None:
    """Look up a user by id."""
    with connect(path) as c:
        return c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def username_or_email_taken(username: str, email: str, path: Path | None = None) -> tuple[bool, bool]:
    """Whether the username and/or email are already registered."""
    with connect(path) as c:
        u = c.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone() is not None
        e = c.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone() is not None
        return u, e


def set_login_state(user_id: int, failed_attempts: int, locked_until: float, path: Path | None = None) -> None:
    """Update failed attempt counter and lock time."""
    with connect(path) as c:
        c.execute("UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?", (failed_attempts, locked_until, user_id))


def update_password(user_id: int, salt: bytes, pw_hash: bytes, algo: str, path: Path | None = None) -> None:
    """Replace a user's password hash."""
    with connect(path) as c:
        c.execute("UPDATE users SET pw_salt = ?, pw_hash = ?, pw_algo = ? WHERE id = ?", (salt, pw_hash, algo, user_id))


def update_display_name(user_id: int, full_name: str, path: Path | None = None) -> None:
    """Change a user's display name."""
    with connect(path) as c:
        c.execute("UPDATE users SET full_name = ? WHERE id = ?", (full_name, user_id))


def delete_user(user_id: int, path: Path | None = None) -> None:
    """Delete a user and, by cascade, their workspace and history."""
    with connect(path) as c:
        c.execute("DELETE FROM analysis_history WHERE user_id = ?", (user_id,))
        c.execute("DELETE FROM workspace WHERE user_id = ?", (user_id,))
        c.execute("DELETE FROM users WHERE id = ?", (user_id,))


# ---------------------------------------------------------------- workspace
def save_workspace(user_id: int, payload: dict[str, Any] | None, path: Path | None = None) -> None:
    """Store (or clear) the user's active sequence."""
    with connect(path) as c:
        if payload is None:
            c.execute("DELETE FROM workspace WHERE user_id = ?", (user_id,))
        else:
            c.execute(
                "INSERT INTO workspace (user_id, payload, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at",
                (user_id, json.dumps(payload), now_iso()),
            )


def load_workspace(user_id: int, path: Path | None = None) -> dict[str, Any] | None:
    """Load the user's active sequence, if any."""
    with connect(path) as c:
        row = c.execute("SELECT payload FROM workspace WHERE user_id = ?", (user_id,)).fetchone()
    return json.loads(row["payload"]) if row else None


# ------------------------------------------------------------------ history
def add_history(user_id: int, tool: str, sequence_name: str, summary: str, source_urls: str = "[]", path: Path | None = None) -> None:
    """Record one analysis run."""
    with connect(path) as c:
        c.execute(
            "INSERT INTO analysis_history (user_id, tool, sequence_name, summary, source_urls, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, tool, sequence_name[:200], summary[:500], source_urls, now_iso()),
        )


def get_history(user_id: int, limit: int | None = None, path: Path | None = None, offset: int = 0) -> list[dict[str, Any]]:
    """Most recent history entries first (optionally one page of them)."""
    q = "SELECT * FROM analysis_history WHERE user_id = ? ORDER BY id DESC"
    args: tuple = (user_id,)
    if limit:
        q += " LIMIT ? OFFSET ?"
        args = (user_id, int(limit), max(0, int(offset)))
    with connect(path) as c:
        rows = c.execute(q, args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["source_urls"] = json.loads(d.get("source_urls") or "[]")
        except json.JSONDecodeError:
            d["source_urls"] = []
        out.append(d)
    return out


def count_history(user_id: int, path: Path | None = None) -> int:
    """Number of history entries of a user."""
    with connect(path) as c:
        return int(c.execute("SELECT COUNT(*) FROM analysis_history WHERE user_id = ?", (user_id,)).fetchone()[0])


def clear_history(user_id: int, path: Path | None = None) -> None:
    """Remove all history entries of a user."""
    with connect(path) as c:
        c.execute("DELETE FROM analysis_history WHERE user_id = ?", (user_id,))
