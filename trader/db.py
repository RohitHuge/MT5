"""SQLite persistence for the trader service (writer side).

Schema shared with the api service (reader side). Both services mount
the same /data volume; WAL mode allows concurrent reads from api while
trader writes.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA busy_timeout=5000;

CREATE TABLE IF NOT EXISTS trades (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    direction    TEXT    NOT NULL,
    contracts    INTEGER NOT NULL,
    entry        REAL    NOT NULL,
    exit_price   REAL,
    initial_sl   REAL,
    peak         REAL,
    reason       TEXT,
    gross_pnl    REAL,
    fee          REAL,
    net_pnl      REAL,
    opened_at    TEXT    NOT NULL,
    closed_at    TEXT
);

CREATE TABLE IF NOT EXISTS state (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    status          TEXT    NOT NULL DEFAULT 'STOPPED',
    bid             REAL,
    ask             REAL,
    buy_stop        REAL,
    sell_stop       REAL,
    direction       TEXT,
    entry           REAL,
    current_sl      REAL,
    peak            REAL,
    unrealised_pnl  REAL,
    bars_held       INTEGER DEFAULT 0,
    trailing        INTEGER DEFAULT 0,
    loss_streak     INTEGER DEFAULT 0,
    bars_since_close INTEGER DEFAULT 0,
    updated_at      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS config (
    id                     INTEGER PRIMARY KEY CHECK (id = 1),
    contracts              INTEGER NOT NULL DEFAULT 50,
    distance_pips          REAL    NOT NULL DEFAULT 10.0,
    initial_sl_pips        REAL    NOT NULL DEFAULT 10.0,
    trail_activation_pips  REAL    NOT NULL DEFAULT 2.0,
    trail_distance_pips    REAL    NOT NULL DEFAULT 2.0,
    trail_step_pips        REAL    NOT NULL DEFAULT 2.0,
    midpoint_bars          INTEGER NOT NULL DEFAULT 20,
    max_holding_bars       INTEGER NOT NULL DEFAULT 240,
    pending_expiry_bars    INTEGER NOT NULL DEFAULT 2,
    max_daily_loss_usd     REAL    NOT NULL DEFAULT 3.0,
    bar_resolution_secs    INTEGER NOT NULL DEFAULT 300,
    cooldown_bars          INTEGER NOT NULL DEFAULT 10,
    emergency_multiplier   REAL    NOT NULL DEFAULT 4.0,
    cooldown_enabled       INTEGER NOT NULL DEFAULT 1,
    active_strategy        TEXT    NOT NULL DEFAULT 'V22-shad',
    updated_at             TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS balance_snapshots (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT    NOT NULL,
    balance REAL    NOT NULL,
    equity  REAL
);

CREATE TABLE IF NOT EXISTS control (
    id      INTEGER PRIMARY KEY CHECK (id = 1),
    action  TEXT,
    set_at  TEXT
);

CREATE TABLE IF NOT EXISTS shadow_trades (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy    TEXT    NOT NULL,
    direction   TEXT,
    entry       REAL,
    exit_price  REAL,
    initial_sl  REAL,
    net_pnl     REAL,
    net_pnl_rs  REAL,
    reason      TEXT,
    opened_at   TEXT,
    closed_at   TEXT
);

CREATE INDEX IF NOT EXISTS idx_trades_opened   ON trades(opened_at);
CREATE INDEX IF NOT EXISTS idx_snapshots_ts    ON balance_snapshots(ts);
CREATE INDEX IF NOT EXISTS idx_shadow_strategy ON shadow_trades(strategy, closed_at);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(path: str) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # Migrate existing databases — add new columns if missing
    for col, definition in [
        ("distance_pips",         "REAL    NOT NULL DEFAULT 10.0"),
        ("initial_sl_pips",       "REAL    NOT NULL DEFAULT 10.0"),
        ("trail_activation_pips", "REAL    NOT NULL DEFAULT 2.0"),
        ("trail_distance_pips",   "REAL    NOT NULL DEFAULT 2.0"),
        ("trail_step_pips",       "REAL    NOT NULL DEFAULT 2.0"),
        ("midpoint_bars",         "INTEGER NOT NULL DEFAULT 20"),
        ("max_holding_bars",      "INTEGER NOT NULL DEFAULT 240"),
        ("pending_expiry_bars",   "INTEGER NOT NULL DEFAULT 2"),
        ("max_daily_loss_usd",    "REAL    NOT NULL DEFAULT 3.0"),
        ("bar_resolution_secs",   "INTEGER NOT NULL DEFAULT 300"),
        ("cooldown_bars",         "INTEGER NOT NULL DEFAULT 10"),
        ("emergency_multiplier",  "REAL    NOT NULL DEFAULT 4.0"),
        ("cooldown_enabled",      "INTEGER NOT NULL DEFAULT 1"),
        ("active_strategy",       "TEXT    NOT NULL DEFAULT 'V22-shad'"),
    ]:
        try:
            conn.execute(f"ALTER TABLE config ADD COLUMN {col} {definition}")
            conn.commit()
        except Exception:
            pass  # column already exists
    for col, definition in [
        ("loss_streak",      "INTEGER DEFAULT 0"),
        ("bars_since_close", "INTEGER DEFAULT 0"),
    ]:
        try:
            conn.execute(f"ALTER TABLE state ADD COLUMN {col} {definition}")
            conn.commit()
        except Exception:
            pass  # column already exists
    # Seed default config row if missing
    conn.execute("""
        INSERT OR IGNORE INTO config (
            id, contracts, distance_pips, initial_sl_pips,
            trail_activation_pips, trail_distance_pips, trail_step_pips,
            midpoint_bars, max_holding_bars, pending_expiry_bars,
            max_daily_loss_usd, bar_resolution_secs, cooldown_bars,
            emergency_multiplier, cooldown_enabled, active_strategy, updated_at
        ) VALUES (
            1, 1, 10.0, 20.0,
            12.0, 8.0, 4.0,
            20, 48, 2,
            2.0, 300, 10,
            4.0, 1, 'V22-shad', datetime('now')
        )
    """)
    conn.execute("""
        INSERT OR IGNORE INTO state (id, status, updated_at)
        VALUES (1, 'STOPPED', ?)
    """, (_now(),))
    conn.commit()


def upsert_state(conn: sqlite3.Connection, **kwargs: Any) -> None:
    kwargs.setdefault("updated_at", _now())
    fields = ", ".join(f"{k}=excluded.{k}" for k in kwargs)
    cols   = ", ".join(kwargs.keys())
    placeholders = ", ".join("?" * len(kwargs))
    conn.execute(f"""
        INSERT INTO state (id, {cols}) VALUES (1, {placeholders})
        ON CONFLICT(id) DO UPDATE SET {fields}
    """, list(kwargs.values()))
    conn.commit()


def insert_trade(conn: sqlite3.Connection, trade: dict[str, Any]) -> int:
    cur = conn.execute("""
        INSERT INTO trades
            (direction, contracts, entry, exit_price, initial_sl, peak,
             reason, gross_pnl, fee, net_pnl, opened_at, closed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        trade.get("direction"),
        trade.get("contracts"),
        trade.get("entry"),
        trade.get("exit_price"),
        trade.get("initial_sl"),
        trade.get("peak"),
        trade.get("reason"),
        trade.get("gross_pnl"),
        trade.get("fee"),
        trade.get("net_pnl"),
        trade.get("opened_at"),
        trade.get("closed_at"),
    ))
    conn.commit()
    return cur.lastrowid or 0


def insert_snapshot(conn: sqlite3.Connection, balance: float, equity: float | None = None) -> None:
    conn.execute(
        "INSERT INTO balance_snapshots (ts, balance, equity) VALUES (?, ?, ?)",
        (_now(), balance, equity),
    )
    conn.commit()


def get_config_row(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM config WHERE id=1").fetchone()
    return dict(row) if row else {}


def get_control_action(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT action FROM control WHERE id=1").fetchone()
    return row["action"] if row else None


def clear_control(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE control SET action=NULL WHERE id=1")
    conn.commit()


def set_control(conn: sqlite3.Connection, action: str) -> None:
    conn.execute("""
        INSERT INTO control (id, action, set_at) VALUES (1, ?, ?)
        ON CONFLICT(id) DO UPDATE SET action=excluded.action, set_at=excluded.set_at
    """, (action, _now()))
    conn.commit()


def daily_realised_pnl(conn: sqlite3.Connection) -> float:
    row = conn.execute("""
        SELECT COALESCE(SUM(net_pnl), 0) FROM trades
        WHERE date(opened_at) = date('now')
        AND closed_at IS NOT NULL
    """).fetchone()
    return float(row[0]) if row else 0.0


def insert_shadow_trade(conn: sqlite3.Connection, strategy: str, trade: dict) -> None:
    conn.execute(
        """INSERT INTO shadow_trades
           (strategy, direction, entry, exit_price, initial_sl,
            net_pnl, net_pnl_rs, reason, opened_at, closed_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (strategy,
         trade["direction"], trade["entry"], trade["exit_price"],
         trade["initial_sl"], trade["net_pnl"], trade["net_pnl_rs"],
         trade["reason"], trade["opened_at"], trade["closed_at"]),
    )
    conn.commit()


def restore_engine_state(conn: sqlite3.Connection) -> tuple[int, int]:
    """Derive (loss_streak, bars_since_close) from trade history on startup.

    Called once before the engine loop starts so a redeploy does not reset
    cooldown and loss tracking.  Returns (0, 999) on a clean slate so the
    first arm is immediate.
    """
    from datetime import datetime, timezone

    rows = conn.execute(
        "SELECT net_pnl, closed_at FROM trades "
        "WHERE closed_at IS NOT NULL ORDER BY closed_at DESC LIMIT 20"
    ).fetchall()

    if not rows:
        return 0, 999

    # bars_since_close: elapsed 5m bars since the most recent trade closed
    try:
        closed_dt = datetime.fromisoformat(rows[0]["closed_at"])
        elapsed   = (datetime.now(timezone.utc) - closed_dt).total_seconds()
        bars_since_close = max(0, int(elapsed / 300))
    except Exception:
        bars_since_close = 999

    # loss_streak: consecutive losses counting backwards from latest trade
    streak = 0
    for row in rows:
        if float(row["net_pnl"]) < 0:
            streak += 1
        else:
            break

    return streak, bars_since_close


def shadow_summary_today(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT strategy,
                  COUNT(*) as n,
                  SUM(CASE WHEN net_pnl > 0 THEN 1 ELSE 0 END) as wins,
                  SUM(net_pnl_rs) as net_rs,
                  MAX(closed_at) as last_trade
           FROM shadow_trades
           WHERE date(closed_at) = date('now')
           GROUP BY strategy"""
    ).fetchall()
    return [dict(r) for r in rows]
