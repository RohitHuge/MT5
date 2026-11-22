"""SQLite persistence for the OCO control/telemetry service.

One database, WAL mode, short-lived connections guarded by a process-wide lock.
The control service is the only writer.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_DB_PATH = os.getenv("OCO_DB_PATH", "/var/lib/oco-control/oco.db")
_LOCK = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS state (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    json       TEXT NOT NULL,
    state      TEXT,
    enabled    INTEGER,
    group_id   TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS config (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    json       TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trades (
    ticket     INTEGER NOT NULL,
    direction  TEXT,
    entry      REAL,
    initial_sl REAL,
    final_sl   REAL,
    peak       REAL,
    exit_price REAL,
    reason     TEXT,
    lots       REAL,
    profit     REAL,
    opened_at  TEXT,
    closed_at  TEXT,
    bars_held  INTEGER,
    PRIMARY KEY (ticket, closed_at)
);

CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT NOT NULL,
    level   TEXT,
    type    TEXT,
    payload TEXT
);

CREATE INDEX IF NOT EXISTS idx_trades_closed_at ON trades(closed_at);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    Path(_DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(_DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


@contextmanager
def _db():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init() -> None:
    with _LOCK, _db() as c:
        c.executescript(SCHEMA)


def save_state(state: dict[str, Any]) -> None:
    raw = json.dumps(state, separators=(",", ":"), default=str)
    with _LOCK, _db() as c:
        c.execute(
            """
            INSERT INTO state (id, json, state, enabled, group_id, updated_at)
            VALUES (1, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                json=excluded.json, state=excluded.state, enabled=excluded.enabled,
                group_id=excluded.group_id, updated_at=excluded.updated_at
            """,
            (
                raw,
                state.get("state"),
                1 if state.get("enabled") else 0,
                state.get("group") or "",
                now_iso(),
            ),
        )


def get_state() -> dict[str, Any] | None:
    with _db() as c:
        row = c.execute("SELECT json, updated_at FROM state WHERE id = 1").fetchone()
    if row is None:
        return None
    try:
        parsed = json.loads(row["json"])
    except json.JSONDecodeError:
        parsed = None
    return {"state": parsed, "updated_at": row["updated_at"]}


def save_config(config: dict[str, Any]) -> None:
    raw = json.dumps(config, separators=(",", ":"), default=str)
    with _LOCK, _db() as c:
        c.execute(
            """
            INSERT INTO config (id, json, updated_at) VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET json=excluded.json, updated_at=excluded.updated_at
            """,
            (raw, now_iso()),
        )


def get_config() -> dict[str, Any] | None:
    with _db() as c:
        row = c.execute("SELECT json, updated_at FROM config WHERE id = 1").fetchone()
    if row is None:
        return None
    try:
        parsed = json.loads(row["json"])
    except json.JSONDecodeError:
        parsed = None
    return {"config": parsed, "updated_at": row["updated_at"]}


def insert_trades(trades: list[dict[str, Any]]) -> int:
    """Insert new closed trades. Returns the number actually inserted."""
    inserted = 0
    with _LOCK, _db() as c:
        for t in trades:
            cur = c.execute(
                """
                INSERT OR IGNORE INTO trades
                    (ticket, direction, entry, initial_sl, final_sl, peak, exit_price,
                     reason, lots, profit, opened_at, closed_at, bars_held)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(t.get("ticket") or 0),
                    t.get("direction"),
                    t.get("entry"),
                    t.get("initial_sl"),
                    t.get("final_sl"),
                    t.get("peak"),
                    t.get("exit_price"),
                    t.get("reason"),
                    t.get("lots"),
                    t.get("profit"),
                    t.get("opened_at"),
                    t.get("closed_at"),
                    t.get("bars_held"),
                ),
            )
            if cur.rowcount > 0:
                inserted += 1
    return inserted


def get_trades(limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    with _db() as c:
        rows = c.execute(
            "SELECT * FROM trades ORDER BY closed_at DESC LIMIT ? OFFSET ?",
            (max(1, min(limit, 1000)), max(0, offset)),
        ).fetchall()
    return [dict(r) for r in rows]


def log_event(level: str, kind: str, payload: Any) -> None:
    if not isinstance(payload, str):
        payload = json.dumps(payload, separators=(",", ":"), default=str)
    with _LOCK, _db() as c:
        c.execute(
            "INSERT INTO events (ts, level, type, payload) VALUES (?, ?, ?, ?)",
            (now_iso(), level, kind, payload),
        )


def get_events(limit: int = 100) -> list[dict[str, Any]]:
    with _db() as c:
        rows = c.execute(
            "SELECT id, ts, level, type, payload FROM events ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 1000)),),
        ).fetchall()
    return [dict(r) for r in rows]


def set_meta(key: str, value: str) -> None:
    with _LOCK, _db() as c:
        c.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def get_meta(key: str) -> str | None:
    with _db() as c:
        row = c.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None
