"""Read-only SQLite access for the api service.

Shares the same /data/oco.db written by the trader service.
WAL mode on the trader side lets us read without blocking writes.
"""
from __future__ import annotations

import sqlite3
from datetime import date, timezone
from pathlib import Path
from typing import Any

from models import BalancePoint, ConfigData, StateData, TradeSummary, TradeRow


def connect(path: str) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        path,
        check_same_thread = False,
        timeout           = 5,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


# ── state ────────────────────────────────────────────────────────────────────

def get_state(conn: sqlite3.Connection) -> StateData | None:
    row = conn.execute("SELECT * FROM state WHERE id=1").fetchone()
    if row is None:
        return None
    d = dict(row)
    return StateData(
        status         = d.get("status") or "STOPPED",
        bid            = d.get("bid"),
        ask            = d.get("ask"),
        buy_stop       = d.get("buy_stop"),
        sell_stop      = d.get("sell_stop"),
        direction      = d.get("direction"),
        entry          = d.get("entry"),
        current_sl     = d.get("current_sl"),
        peak           = d.get("peak"),
        unrealised_pnl = d.get("unrealised_pnl"),
        bars_held        = d.get("bars_held") or 0,
        trailing         = bool(d.get("trailing") or 0),
        loss_streak      = d.get("loss_streak") or 0,
        bars_since_close = d.get("bars_since_close") or 0,
        updated_at       = d.get("updated_at") or "",
    )


# ── trades ───────────────────────────────────────────────────────────────────

def get_trades_today(conn: sqlite3.Connection) -> TradeSummary:
    today = date.today().isoformat()
    rows  = conn.execute("""
        SELECT id, direction, contracts, entry, exit_price, initial_sl,
               peak, reason, gross_pnl, fee, net_pnl, opened_at, closed_at
        FROM trades
        WHERE date(opened_at) = ?
        ORDER BY opened_at DESC
    """, (today,)).fetchall()

    trades    = [TradeRow(**dict(r)) for r in rows]
    closed    = [t for t in trades if t.closed_at is not None]
    wins      = [t for t in closed if (t.net_pnl or 0) > 0]
    total_net = sum(t.net_pnl or 0 for t in closed)
    total_fee = sum(t.fee      or 0 for t in closed)
    win_rate  = len(wins) / len(closed) * 100 if closed else 0.0
    gross_w   = sum(t.gross_pnl or 0 for t in wins)
    gross_l   = sum(t.gross_pnl or 0 for t in closed if (t.gross_pnl or 0) <= 0)
    pf        = gross_w / abs(gross_l) if gross_l < 0 else None

    return TradeSummary(
        trades         = trades,
        total_trades   = len(closed),
        wins           = len(wins),
        losses         = len(closed) - len(wins),
        win_rate_pct   = round(win_rate, 1),
        total_net_pnl  = round(total_net, 4),
        total_fees     = round(total_fee, 4),
        profit_factor  = round(pf, 3) if pf is not None else None,
    )


def get_all_trades(
    conn: sqlite3.Connection,
    limit: int = 200,
    offset: int = 0,
) -> list[TradeRow]:
    rows = conn.execute("""
        SELECT id, direction, contracts, entry, exit_price, initial_sl,
               peak, reason, gross_pnl, fee, net_pnl, opened_at, closed_at
        FROM trades
        ORDER BY opened_at DESC
        LIMIT ? OFFSET ?
    """, (min(limit, 1000), max(0, offset))).fetchall()
    return [TradeRow(**dict(r)) for r in rows]


# ── balance ───────────────────────────────────────────────────────────────────

def get_balance_history(conn: sqlite3.Connection, limit: int = 100) -> list[BalancePoint]:
    rows = conn.execute("""
        SELECT ts, balance, equity
        FROM balance_snapshots
        ORDER BY ts DESC
        LIMIT ?
    """, (min(limit, 500),)).fetchall()
    return [BalancePoint(ts=r["ts"], balance=r["balance"], equity=r["equity"]) for r in rows]


# ── config ────────────────────────────────────────────────────────────────────

def get_config(conn: sqlite3.Connection) -> ConfigData | None:
    row = conn.execute("SELECT * FROM config WHERE id=1").fetchone()
    if row is None:
        return None
    d = dict(row)
    return ConfigData(
        contracts             = d["contracts"],
        distance_pips         = d["distance_pips"],
        initial_sl_pips       = d["initial_sl_pips"],
        trail_activation_pips = d["trail_activation_pips"],
        trail_distance_pips   = d["trail_distance_pips"],
        trail_step_pips       = d["trail_step_pips"],
        midpoint_bars         = d["midpoint_bars"],
        max_holding_bars      = d["max_holding_bars"],
        pending_expiry_bars   = d["pending_expiry_bars"],
        max_daily_loss_usd    = d["max_daily_loss_usd"],
        emergency_multiplier  = float(d.get("emergency_multiplier", 4.0)),
        cooldown_enabled      = bool(int(d.get("cooldown_enabled", 1))),
        active_strategy       = str(d.get("active_strategy", "V22-shad")),
        updated_at            = d["updated_at"],
    )


def update_config(conn: sqlite3.Connection, patch: dict[str, Any]) -> None:
    if not patch:
        return
    from datetime import datetime
    patch["updated_at"] = datetime.now(timezone.utc).isoformat()
    sets   = ", ".join(f"{k}=?" for k in patch)
    vals   = list(patch.values())
    conn.execute(f"UPDATE config SET {sets} WHERE id=1", vals)
    conn.commit()


# ── reset ─────────────────────────────────────────────────────────────────────

def clear_history(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM trades")
    conn.execute("DELETE FROM balance_snapshots")
    conn.commit()


# ── control ───────────────────────────────────────────────────────────────────

def set_control(conn: sqlite3.Connection, action: str) -> None:
    from datetime import datetime
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("""
        INSERT INTO control (id, action, set_at) VALUES (1, ?, ?)
        ON CONFLICT(id) DO UPDATE SET action=excluded.action, set_at=excluded.set_at
    """, (action, now))
    conn.commit()


# ── shadow strategies ─────────────────────────────────────────────────────────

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


def get_shadow_trades(
    conn: sqlite3.Connection,
    strategy: str | None = None,
    limit: int = 50,
) -> list[dict]:
    if strategy:
        rows = conn.execute(
            "SELECT * FROM shadow_trades WHERE strategy=? ORDER BY closed_at DESC LIMIT ?",
            (strategy, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM shadow_trades ORDER BY closed_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]
