"""OCO control/telemetry service.

Runs next to the MT5 terminal. Polls the EA's strategy state and closed-trade
history into SQLite, and exposes a token-protected API for the main backend.

It makes no trading decisions: enable/disable/config are proxied straight to
the EA. In production this binds to the Tailscale IP only.
"""
from __future__ import annotations

import hmac
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

import db
from ea import EaClient, EaError

EA_URL        = os.getenv("EA_URL", "http://127.0.0.1:8002").rstrip("/")
BIND          = os.getenv("OCO_CONTROL_BIND", "127.0.0.1")
PORT          = int(os.getenv("OCO_CONTROL_PORT", "8090"))
TOKEN         = os.getenv("OCO_API_TOKEN", "")
POLL_INTERVAL = float(os.getenv("POLL_INTERVAL", "2.0"))
LOG_LEVEL     = os.getenv("LOG_LEVEL", "INFO").upper()

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("oco-control")

_ea = EaClient(EA_URL)
_lock = threading.Lock()
_cache: dict[str, Any] = {
    "ea_ok": False,
    "last_poll": None,
    "last_error": "",
    "last_error_log": 0.0,
}
_stop = threading.Event()


# ─────────────────────────────────────────────────────────────────────────────
# Poller
# ─────────────────────────────────────────────────────────────────────────────

def poller() -> None:
    prev_key: tuple | None = None

    while not _stop.is_set():
        try:
            state = _ea.state()
            db.save_state(state)

            key = (state.get("state"), state.get("enabled"), state.get("group"))
            if prev_key is not None and key != prev_key:
                db.log_event(
                    "info",
                    "state",
                    {"from": list(prev_key), "to": list(key)},
                )
                log.info("state change %s -> %s", prev_key, key)
            prev_key = key

            history = _ea.history()
            if history:
                inserted = db.insert_trades(history)
                if inserted:
                    db.log_event("info", "trades", {"inserted": inserted})
                    log.info("inserted %d closed trade(s)", inserted)

            with _lock:
                _cache["ea_ok"] = True
                _cache["last_error"] = ""
                _cache["last_poll"] = db.now_iso()

        except EaError as exc:
            with _lock:
                _cache["ea_ok"] = False
                _cache["last_error"] = str(exc)
                _cache["last_poll"] = db.now_iso()
                should_log = (time.time() - _cache["last_error_log"]) > 60.0
                if should_log:
                    _cache["last_error_log"] = time.time()
            if should_log:
                db.log_event("warn", "ea_error", str(exc))
                log.warning("EA poll failed: %s", exc)

        _stop.wait(POLL_INTERVAL)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    db.log_event("info", "service", {"event": "started", "ea_url": EA_URL})
    try:
        db.save_config(_ea.config())
    except EaError as exc:
        log.warning("initial config fetch failed: %s", exc)

    thread = threading.Thread(target=poller, daemon=True, name="oco-poller")
    thread.start()
    log.info("poller started | ea=%s | db=%s", EA_URL, os.getenv("OCO_DB_PATH"))
    yield
    _stop.set()
    db.log_event("info", "service", {"event": "stopped"})


app = FastAPI(title="OCO Control", version="1.0.0", lifespan=lifespan)


# ─────────────────────────────────────────────────────────────────────────────
# Auth
# ─────────────────────────────────────────────────────────────────────────────

@app.middleware("http")
async def require_token(request: Request, call_next):
    if TOKEN and request.url.path != "/health":
        header = request.headers.get("authorization", "")
        if not header.startswith("Bearer ") or not hmac.compare_digest(header[7:], TOKEN):
            return JSONResponse(status_code=401, content={"error": "unauthorized"})
    return await call_next(request)


# ─────────────────────────────────────────────────────────────────────────────
# Endpoints
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/health")
def health() -> dict[str, Any]:
    with _lock:
        cache = dict(_cache)
    try:
        db.get_state()
        db_ok = True
    except Exception:
        db_ok = False
    return {
        "ok": True,
        "service": "oco-control",
        "db": db_ok,
        "ea_url": EA_URL,
        **{k: cache[k] for k in ("ea_ok", "last_poll", "last_error")},
    }


@app.get("/state")
def state() -> dict[str, Any]:
    try:
        live = _ea.state()
        db.save_state(live)
        with _lock:
            ea_ok = True
        return {"ea_live": ea_ok, "state": live, "updated_at": db.now_iso()}
    except EaError as exc:
        stored = db.get_state() or {"state": None, "updated_at": None}
        return {"ea_live": False, "stale": True, "error": str(exc), **stored}


@app.get("/config")
def get_config() -> dict[str, Any]:
    try:
        cfg = _ea.config()
        db.save_config(cfg)
        return {"config": cfg, "stale": False}
    except EaError as exc:
        stored = db.get_config()
        return {
            "config": stored["config"] if stored else None,
            "updated_at": stored["updated_at"] if stored else None,
            "stale": True,
            "error": str(exc),
        }


@app.post("/config")
def post_config(body: dict = Body(...)) -> Any:
    try:
        result = _ea.set_config(body)
    except EaError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if isinstance(result, dict) and result.get("ok") and isinstance(result.get("config"), dict):
        db.save_config(result["config"])
    db.log_event("info", "config", result)
    return result


def _control(on: bool) -> Any:
    try:
        result = _ea.enable(on)
    except EaError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    db.log_event("info", "control", {"enabled": on, "result": result})
    return result


@app.post("/control/enable")
def control_enable() -> Any:
    return _control(True)


@app.post("/control/disable")
def control_disable() -> Any:
    return _control(False)


@app.post("/control/reset")
def control_reset() -> Any:
    """Clear a latched fault. Refused by the EA while it still has exposure."""
    try:
        result = _ea.reset()
    except EaError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    db.log_event("info", "reset", result)
    return result


@app.get("/sessions")
def sessions() -> Any:
    """Session windows as computed by the EA (single source of truth)."""
    try:
        return _ea.sessions()
    except EaError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/trades")
def trades(limit: int = 100, offset: int = 0) -> dict[str, Any]:
    return {"trades": db.get_trades(limit=limit, offset=offset)}


@app.get("/events")
def events(limit: int = 100) -> dict[str, Any]:
    return {"events": db.get_events(limit=limit)}


@app.get("/orders")
def orders() -> dict[str, Any]:
    try:
        return {"orders": _ea.orders()}
    except EaError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/positions")
def positions() -> dict[str, Any]:
    try:
        return {"positions": _ea.positions()}
    except EaError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/account")
def account() -> dict[str, Any]:
    """Live account summary straight from the EA (login, balance, equity)."""
    try:
        data = _ea.account()
        return {"ok": True, "account": data}
    except EaError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


if __name__ == "__main__":
    uvicorn.run(app, host=BIND, port=PORT, log_level=LOG_LEVEL.lower())
