"""Trader service entry point.

Wires together: config -> DB -> WS feed -> OCO engine.
Graceful shutdown on SIGTERM/SIGINT: cancel open orders, flush DB, exit.

Environment variables:
    DELTA_ENV, DELTA_API_KEY, DELTA_API_SECRET  (required for live orders)
    DELTA_SYMBOL      default XAUTUSD
    DB_PATH           default /data/oco.db
    DRY_RUN           default false   (set true for smoke testing)
    LOG_LEVEL         default INFO
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys

from config import TradingConfig, load_env_config, load_trading_config
from db import connect, get_config_row, init_db, upsert_state
from delta_client import DeltaClient, DeltaError
from delta_ws import stream_ticks
from engine import OcoEngine

logging.basicConfig(
    level   = os.getenv("LOG_LEVEL", "INFO").upper(),
    format  = "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt = "%Y-%m-%dT%H:%M:%S",
    stream  = sys.stdout,
)
log = logging.getLogger("delta.main")


async def main() -> None:
    env = load_env_config()

    log.info(
        "starting trader  env=%s  symbol=%s  dry_run=%s  db=%s",
        env.env, env.symbol, env.dry_run, env.db_path,
    )

    if not env.dry_run and (not env.api_key or not env.api_secret):
        log.error("DELTA_API_KEY / DELTA_API_SECRET not set and DRY_RUN is false — aborting")
        sys.exit(1)

    # ── DB ────────────────────────────────────────────────────────────────
    conn = connect(env.db_path)
    init_db(conn)
    log.info("DB initialised: %s", env.db_path)

    if env.auto_start:
        from db import set_control
        set_control(conn, "start")
        log.info("AUTO_START=true — queued start command")

    # ── REST client ───────────────────────────────────────────────────────
    client = DeltaClient(env.api_key, env.api_secret, env.rest_url)
    if not env.dry_run:
        offset = client.sync_clock(env.symbol)
        log.info("clock offset vs Delta: %+.2fs", offset)

    # ── Resolve product_id ────────────────────────────────────────────────
    product_id = 0
    if not env.dry_run:
        try:
            prod = client.product(env.symbol)
            if isinstance(prod, dict) and prod.get("id"):
                product_id = int(prod["id"])
            log.info("product_id=%d  symbol=%s", product_id, env.symbol)
        except DeltaError as exc:
            log.error("could not resolve product_id: %s", exc)
            sys.exit(1)
    else:
        product_id = 0   # unused in dry-run
        log.info("[DRY] skipping product_id lookup")

    # ── Load trading config from DB ───────────────────────────────────────
    row = get_config_row(conn)
    cfg = load_trading_config(row) if row else TradingConfig()
    log.info(
        "config: contracts=%d  dist=%.1fp  sl=%.1fp  trail=%.1fp/%.1fp",
        cfg.contracts, cfg.distance_pips, cfg.initial_sl_pips,
        cfg.trail_activation_pips, cfg.trail_distance_pips,
    )

    # ── Engine + WS ───────────────────────────────────────────────────────
    engine    = OcoEngine(product_id=product_id, dry_run=env.dry_run)
    tick_q    = asyncio.Queue(maxsize=500)
    stop_evt  = asyncio.Event()

    async def _run_ws():
        await stream_ticks(env.symbol, env.ws_url, tick_q, stop_evt)

    async def _run_engine():
        await engine.run(tick_q, conn, client, cfg, stop_evt)

    # ── Signal handling ───────────────────────────────────────────────────
    loop = asyncio.get_running_loop()

    def _handle_shutdown(signame: str) -> None:
        log.info("received %s — stopping", signame)
        stop_evt.set()
        engine.stop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda s=sig.name: _handle_shutdown(s))
        except (NotImplementedError, AttributeError):
            pass  # Windows

    # ── Run ───────────────────────────────────────────────────────────────
    ws_task     = asyncio.create_task(_run_ws(),     name="ws-feed")
    engine_task = asyncio.create_task(_run_engine(), name="engine")

    try:
        await asyncio.gather(ws_task, engine_task)
    except asyncio.CancelledError:
        pass
    finally:
        stop_evt.set()
        engine.stop()
        ws_task.cancel()
        engine_task.cancel()

        # Flatten any open position on shutdown
        if engine.trade is not None and not env.dry_run:
            log.info("shutdown: flattening open position")
            try:
                client.flatten(product_id, cfg.contracts)
            except Exception as exc:
                log.error("flatten on shutdown failed: %s", exc)

        upsert_state(conn, status="STOPPED")
        conn.close()
        log.info("trader stopped cleanly")


if __name__ == "__main__":
    asyncio.run(main())
