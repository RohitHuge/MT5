"""FastAPI backend for the Delta OCO trading dashboard.

Endpoints:
    GET  /health
    GET  /api/state
    GET  /api/trades              today's trades + stats
    GET  /api/trades/all          all historical trades (paginated)
    GET  /api/balance             last 100 balance snapshots
    GET  /api/config
    PATCH /api/config             hot-patch trading params (trader picks up in 60s)
    POST /api/control             start | stop | flatten | force_arm

WebSocket:
    WS /ws/live                   push state + trade events every 500ms
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from db import (
    clear_history,
    connect,
    get_balance_history,
    get_config,
    get_state,
    get_trades_today,
    get_all_trades,
    set_control,
    update_config,
    shadow_summary_today,
    get_shadow_trades,
)
from models import ApiResponse, ConfigPatch, ControlRequest

logging.basicConfig(
    level   = os.getenv("LOG_LEVEL", "INFO").upper(),
    format  = "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream  = sys.stdout,
)
log = logging.getLogger("delta.api")

DB_PATH = os.getenv("DB_PATH", "/data/oco.db")


# ── WebSocket manager ─────────────────────────────────────────────────────────

class ConnectionManager:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)
        log.info("WS client connected  total=%d", len(self._clients))

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)
        log.info("WS client disconnected  total=%d", len(self._clients))

    async def broadcast(self, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        msg = json.dumps(payload)
        for ws in list(self._clients):
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)


manager = ConnectionManager()


# ── background pusher ─────────────────────────────────────────────────────────

_last_state_hash:    str = ""
_last_trade_id:      int = 0
_last_snapshot_id:   int = 0


async def _push_loop(db_path: str) -> None:
    global _last_state_hash, _last_trade_id, _last_snapshot_id
    conn = connect(db_path)
    log.info("WS push loop started")

    while True:
        try:
            # Push state if changed
            state = get_state(conn)
            if state:
                h = f"{state.status}|{state.bid}|{state.ask}|{state.unrealised_pnl}|{state.current_sl}"
                if h != _last_state_hash:
                    _last_state_hash = h
                    await manager.broadcast({"type": "state", "data": state.model_dump()})

            # Push new trades
            today = get_trades_today(conn)
            new_trades = [
                t for t in today.trades
                if t.id is not None and t.id > _last_trade_id and t.closed_at is not None
            ]
            if new_trades:
                _last_trade_id = max(t.id for t in new_trades if t.id)
                for t in new_trades:
                    await manager.broadcast({"type": "trade", "data": t.model_dump()})
                await manager.broadcast({"type": "summary", "data": {
                    "total_trades":   today.total_trades,
                    "wins":           today.wins,
                    "losses":         today.losses,
                    "win_rate_pct":   today.win_rate_pct,
                    "total_net_pnl":  today.total_net_pnl,
                    "profit_factor":  today.profit_factor,
                }})

            # Push new balance snapshots
            snaps = get_balance_history(conn, limit=1)
            if snaps:
                snap = snaps[0]
                snap_id = conn.execute(
                    "SELECT id FROM balance_snapshots ORDER BY id DESC LIMIT 1"
                ).fetchone()
                sid = snap_id[0] if snap_id else 0
                if sid > _last_snapshot_id:
                    _last_snapshot_id = sid
                    await manager.broadcast({"type": "balance", "data": snap.model_dump()})

        except Exception as exc:
            log.warning("push loop error: %s", exc)

        await asyncio.sleep(0.5)


# ── app lifecycle ─────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(_push_loop(DB_PATH), name="ws-pusher")
    yield
    task.cancel()


app = FastAPI(title="Delta OCO API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins     = ["*"],
    allow_credentials = True,
    allow_methods     = ["*"],
    allow_headers     = ["*"],
)


# ── REST endpoints ────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/state")
def api_state():
    conn  = connect(DB_PATH)
    state = get_state(conn)
    conn.close()
    if state is None:
        raise HTTPException(status_code=503, detail="state table not initialised")
    return state


@app.get("/api/trades")
def api_trades_today():
    conn    = connect(DB_PATH)
    summary = get_trades_today(conn)
    conn.close()
    return summary


@app.get("/api/trades/all")
def api_trades_all(limit: int = 200, offset: int = 0):
    conn   = connect(DB_PATH)
    trades = get_all_trades(conn, limit=limit, offset=offset)
    conn.close()
    return {"trades": trades, "count": len(trades)}


@app.get("/api/balance")
def api_balance(limit: int = 100):
    conn    = connect(DB_PATH)
    history = get_balance_history(conn, limit=limit)
    conn.close()
    return {"snapshots": history}


@app.get("/api/config")
def api_config():
    conn = connect(DB_PATH)
    cfg  = get_config(conn)
    conn.close()
    if cfg is None:
        raise HTTPException(status_code=503, detail="config table not initialised")
    return cfg


@app.patch("/api/config", response_model=ApiResponse)
def api_config_patch(patch: ConfigPatch):
    data = patch.model_dump(exclude_none=True)
    if not data:
        return ApiResponse(ok=False, message="no fields to update")

    # Validate contract size > 0
    if "contracts" in data and int(data["contracts"]) < 1:
        raise HTTPException(status_code=422, detail="contracts must be >= 1")

    conn = connect(DB_PATH)
    update_config(conn, data)
    conn.close()
    log.info("config patched: %s", data)
    return ApiResponse(ok=True, message="config updated — takes effect within 60s")


@app.post("/api/control", response_model=ApiResponse)
def api_control(req: ControlRequest):
    if req.action not in ("start", "stop", "flatten", "force_arm"):
        raise HTTPException(status_code=422, detail="action must be start | stop | flatten | force_arm")
    conn = connect(DB_PATH)
    set_control(conn, req.action)
    conn.close()
    log.info("control action queued: %s", req.action)
    return ApiResponse(ok=True, message=f"action '{req.action}' queued")


@app.get("/api/shadow-summary")
def api_shadow_summary():
    """Today's shadow P&L for all strategies + their live state."""
    import json, os
    conn = connect(DB_PATH)
    daily      = shadow_summary_today(conn)
    conn.close()
    daily_map  = {r["strategy"]: r for r in daily}

    states_path = DB_PATH.replace("oco.db", "shadow_states.json")
    live_states: list[dict] = []
    if os.path.exists(states_path):
        try:
            with open(states_path) as f:
                live_states = json.load(f)
        except Exception:
            pass
    states_map = {s["strategy"]: s for s in live_states}

    strategies = ["N03", "V12", "V22-shad", "N11", "N12"]
    result = []
    for name in strategies:
        d    = daily_map.get(name, {})
        s    = states_map.get(name, {})
        n    = d.get("n", 0)
        wins = d.get("wins", 0)
        result.append({
            "strategy":      name,
            "today_trades":  n,
            "today_wins":    wins,
            "today_losses":  n - wins,
            "today_wr":      round(wins / n * 100, 1) if n > 0 else 0.0,
            "today_net_rs":  round(d.get("net_rs") or 0.0, 2),
            "current_state":    s.get("state", "UNKNOWN"),
            "direction":        s.get("direction"),
            "entry":            s.get("entry"),
            "current_sl":       s.get("current_sl"),
            "bsc":              s.get("bsc", 0),
            "streak":           s.get("streak", 0),
            "cooldown_needed":  s.get("cooldown_needed", 5),
            "in_session":       s.get("in_session", False),
        })
    return result


@app.get("/api/shadow-trades")
def api_shadow_trades(strategy: str = None, limit: int = 50):
    conn   = connect(DB_PATH)
    trades = get_shadow_trades(conn, strategy=strategy, limit=min(limit, 500))
    conn.close()
    return {"trades": trades, "count": len(trades)}


@app.post("/api/reset", response_model=ApiResponse)
def api_reset():
    """Clear all trade and balance history. Does not affect live positions."""
    global _last_trade_id, _last_snapshot_id
    conn = connect(DB_PATH)
    clear_history(conn)
    conn.close()
    _last_trade_id    = 0
    _last_snapshot_id = 0
    log.info("trade and balance history cleared")
    return ApiResponse(ok=True, message="history cleared")


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    await manager.connect(ws)

    # Send current state immediately on connect
    try:
        conn    = connect(DB_PATH)
        state   = get_state(conn)
        today   = get_trades_today(conn)
        balance = get_balance_history(conn, limit=200)
        conn.close()
        if state:
            await ws.send_text(json.dumps({"type": "state", "data": state.model_dump()}))
        await ws.send_text(json.dumps({"type": "trades", "data": [
            t.model_dump() for t in today.trades
        ]}))
        await ws.send_text(json.dumps({"type": "summary", "data": {
            "total_trades":  today.total_trades,
            "wins":          today.wins,
            "losses":        today.losses,
            "win_rate_pct":  today.win_rate_pct,
            "total_net_pnl": today.total_net_pnl,
            "profit_factor": today.profit_factor,
        }}))
        await ws.send_text(json.dumps({"type": "balance_history", "data": [
            b.model_dump() for b in reversed(balance)
        ]}))
    except Exception as exc:
        log.warning("initial WS push failed: %s", exc)

    try:
        while True:
            await ws.receive_text()   # keep connection alive, ignore client pings
    except WebSocketDisconnect:
        manager.disconnect(ws)
