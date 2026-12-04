"""OCO breakout engine — async state machine.

States:  STOPPED -> WAITING -> PENDING -> ACTIVE -> WAITING
                                                   -> STOPPED  (daily loss limit)

Ported from scripts/delta_live_testnet.py LiveOco and made async.
Key additions:
  - SQLite writes on every tick (state table) and on trade close (trades table)
  - Hot config reload every CONFIG_RELOAD_INTERVAL_S seconds
  - Control table polling (start / stop / flatten from api)
  - DRY_RUN mode: state machine runs fully but no real API calls are made
  - Balance snapshots on each M1 bar close
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from config import (
    CONTRACT_OZ, FEE_PER_CONTRACT_SIDE, INR_RATE, PIP,
    TradingConfig, load_trading_config,
)
from db import (
    clear_control, daily_realised_pnl, get_config_row, get_control_action,
    insert_snapshot, insert_trade, upsert_state,
)
from delta_client import DeltaClient, DeltaError

log = logging.getLogger("delta.engine")

CONFIG_RELOAD_INTERVAL_S = 60
CONTROL_CHECK_EVERY      = 10   # ticks between control-table polls
SNAPSHOT_EVERY_BAR       = True  # take balance snapshot on each M1 close


@dataclass
class ActiveTrade:
    direction:  str
    entry:      float
    initial_sl: float
    current_sl: float
    peak:       float
    contracts:  int
    order_id:   int   = 0
    stop_id:    int   = 0
    opened_at:  str   = ""
    trailing:   bool  = False
    bars_held:  int   = 0


class OcoEngine:
    def __init__(self, product_id: int, dry_run: bool = False) -> None:
        self.pid     = product_id
        self.dry_run = dry_run

        self.state       = "STOPPED"
        self.trade: Optional[ActiveTrade] = None

        # Bar tracking
        self.bar_minute  = 0
        self.bar_high    = 0.0
        self.bar_low     = 0.0
        self._bar_history: deque[tuple[float, float]] = deque()  # (high, low) per bar

        # Pending OCO levels
        self.buy_stop    = 0.0
        self.sell_stop   = 0.0
        self.level_bar   = 0    # bar_minute when last armed

        # Runtime
        self.tick_count      = 0
        self.last_bid        = 0.0
        self.last_ask        = 0.0
        self.cycles          = 0
        self.expired_count   = 0
        self._last_cfg_reload = 0.0
        self._running        = False

    # ── main loop ────────────────────────────────────────────────────────────

    async def run(
        self,
        tick_queue: asyncio.Queue,
        conn,
        client: DeltaClient,
        cfg: TradingConfig,
    ) -> None:
        self._running = True
        self.state    = "WAITING"
        log.info("engine started  dry_run=%s  pid=%d", self.dry_run, self.pid)
        upsert_state(conn, status="WAITING")

        while self._running:
            try:
                bid, ask, ts = await asyncio.wait_for(tick_queue.get(), timeout=5.0)
            except asyncio.TimeoutError:
                # Still check control even with no ticks
                cfg = await self._maybe_reload_cfg(conn, cfg)
                await self._check_control(conn, client, cfg)
                continue

            self.tick_count += 1
            self.last_bid, self.last_ask = bid, ask
            mid = (bid + ask) / 2.0

            # ── bar boundary ─────────────────────────────────────────────
            minute = ts // 60
            if self.bar_minute == 0:
                self.bar_minute = minute
                self.bar_high = self.bar_low = mid
            elif minute != self.bar_minute:
                await self._on_bar_close(conn, client, cfg, bid, ask)
                self._bar_history.append((self.bar_high, self.bar_low))
                # Trim to midpoint_bars
                while len(self._bar_history) > cfg.midpoint_bars:
                    self._bar_history.popleft()
                self.bar_minute = minute
                self.bar_high = self.bar_low = mid
            else:
                self.bar_high = max(self.bar_high, mid)
                self.bar_low  = min(self.bar_low,  mid)

            # ── state dispatch ───────────────────────────────────────────
            if self.state == "PENDING":
                await self._check_breach(ts, bid, ask, conn, client, cfg)
            elif self.state == "ACTIVE":
                await self._manage(ts, bid, ask, conn, client, cfg)

            # ── write live state every tick ──────────────────────────────
            unrealised = self._unrealised(bid, ask) if self.trade else None
            upsert_state(conn,
                status         = self.state,
                bid            = bid,
                ask            = ask,
                buy_stop       = self.buy_stop  if self.state == "PENDING" else None,
                sell_stop      = self.sell_stop if self.state == "PENDING" else None,
                direction      = self.trade.direction  if self.trade else None,
                entry          = self.trade.entry      if self.trade else None,
                current_sl     = self.trade.current_sl if self.trade else None,
                peak           = self.trade.peak       if self.trade else None,
                unrealised_pnl = unrealised,
                bars_held      = self.trade.bars_held  if self.trade else 0,
                trailing       = int(self.trade.trailing) if self.trade else 0,
            )

            # ── periodic tasks ───────────────────────────────────────────
            if self.tick_count % CONTROL_CHECK_EVERY == 0:
                cfg = await self._maybe_reload_cfg(conn, cfg)
                await self._check_control(conn, client, cfg)

        log.info("engine stopped")
        upsert_state(conn, status="STOPPED")

    # ── bar close ────────────────────────────────────────────────────────────

    async def _on_bar_close(self, conn, client, cfg, bid, ask) -> None:
        log.debug("bar close  state=%s  bars=%d", self.state, len(self._bar_history))

        if self.state == "ACTIVE" and self.trade:
            self.trade.bars_held += 1
            if self.trade.bars_held >= cfg.max_holding_bars:
                await self._close_trade(conn, client, cfg, bid, ask, "TIMEOUT")
                return

        if self.state == "PENDING":
            bars_elapsed = self.bar_minute - self.level_bar
            if bars_elapsed >= cfg.pending_expiry_bars:
                self.expired_count += 1
                log.info("OCO expired  buy=%.2f sell=%.2f", self.buy_stop, self.sell_stop)
                self.state = "WAITING"
                self.buy_stop = self.sell_stop = 0.0

        if self.state == "WAITING":
            await self._arm_oco(conn, cfg, bid, ask)

        # Balance snapshot
        if SNAPSHOT_EVERY_BAR and not self.dry_run:
            try:
                bal = await asyncio.to_thread(client.get_balance)
                insert_snapshot(conn, bal["balance"], bal["available"])
            except Exception as exc:
                log.warning("balance snapshot failed: %s", exc)

    # ── arm OCO ──────────────────────────────────────────────────────────────

    async def _arm_oco(self, conn, cfg, bid, ask) -> None:
        # Need enough bar history for Donchian midpoint
        if len(self._bar_history) < 2:
            return

        daily_pnl = daily_realised_pnl(conn)
        if daily_pnl <= -cfg.max_daily_loss_usd:
            log.warning("daily loss limit reached ($%.4f) — stopping", daily_pnl)
            self.state = "STOPPED"
            self._running = False
            return

        high = max(h for h, _ in self._bar_history)
        low  = min(l for _, l in self._bar_history)
        mid  = (high + low) / 2.0

        self.buy_stop  = round(mid + cfg.distance, 2)
        self.sell_stop = round(mid - cfg.distance, 2)
        self.level_bar = self.bar_minute
        self.cycles   += 1
        self.state     = "PENDING"

        log.info(
            "ARM #%d  ref=%.2f  BUY>%.2f  SELL<%.2f",
            self.cycles, mid, self.buy_stop, self.sell_stop,
        )

    # ── breach check ─────────────────────────────────────────────────────────

    async def _check_breach(self, ts, bid, ask, conn, client, cfg) -> None:
        if ask >= self.buy_stop:
            await self._enter(ts, "BUY", self.buy_stop, bid, ask, conn, client, cfg)
        elif bid <= self.sell_stop:
            await self._enter(ts, "SELL", self.sell_stop, bid, ask, conn, client, cfg)

    # ── entry ─────────────────────────────────────────────────────────────────

    async def _enter(self, ts, direction, level, bid, ask, conn, client, cfg) -> None:
        log.info("ENTER %s @ %.2f  (spread $%.3f)", direction, level, ask - bid)
        entry = level

        if not self.dry_run:
            guess = ask if direction == "BUY" else bid

            # Cancel any stale bracket orders from a previous trade before placing a new one.
            # Delta rejects new bracket orders if any old bracket stop order is still open.
            try:
                await asyncio.to_thread(client.cancel_all, self.pid)
                await asyncio.sleep(0.5)
            except DeltaError as exc:
                log.warning("pre-entry cancel_all failed: %s", exc)

            # Abort if still holding a position (e.g. orphaned from manual intervention)
            size = await asyncio.to_thread(client.position_size, self.pid)
            if size != 0:
                log.warning("non-flat before entry (%d contracts) — aborting", size)
                self.state = "WAITING"
                return

            # Set bracket stop directly at our target SL from the estimated fill price.
            # This is the real stop level — not a temporary wide one — so the account is
            # protected even if the fine-tune update below fails.
            init_sl = round(
                guess - cfg.initial_sl if direction == "BUY" else guess + cfg.initial_sl, 2
            )
            try:
                r = await asyncio.to_thread(client.place_order, {
                    "product_id":              self.pid,
                    "size":                    cfg.contracts,
                    "side":                    direction.lower(),
                    "order_type":              "market_order",
                    "bracket_stop_loss_price": f"{init_sl:.2f}",
                })
                entry = float(r.get("average_fill_price") or 0) or guess
                await asyncio.sleep(1.5)   # wait for bracket stop to appear in open orders

                stop_ord = await asyncio.to_thread(client.find_stop_order, self.pid)
                if stop_ord is None:
                    log.error("NO STOP ORDER after fill — flattening")
                    await asyncio.to_thread(client.flatten, self.pid, cfg.contracts)
                    self.state = "WAITING"
                    return
                stop_id = int(stop_ord["id"])

                # Fine-tune stop from estimated fill price to actual fill price
                sl_price = round(
                    entry - cfg.initial_sl if direction == "BUY" else entry + cfg.initial_sl, 2
                )
                ok = await asyncio.to_thread(
                    client.update_stop_order, stop_id, self.pid, cfg.contracts, sl_price
                )
                if not ok:
                    log.error(
                        "STOP UPDATE FAILED (stop at %.2f wanted %.2f) — flattening",
                        init_sl, sl_price,
                    )
                    await asyncio.to_thread(client.flatten, self.pid, cfg.contracts)
                    await asyncio.to_thread(client.cancel_all, self.pid)
                    self.state = "WAITING"
                    return
            except DeltaError as exc:
                log.error("entry failed: %s", exc)
                self.state = "WAITING"
                return
        else:
            # DRY_RUN: simulate fill at stop level
            stop_id = 0
            sl_price = round(
                entry - cfg.initial_sl if direction == "BUY" else entry + cfg.initial_sl, 2
            )
            log.info("[DRY] simulated fill entry=%.2f sl=%.2f", entry, sl_price)

        self.trade = ActiveTrade(
            direction  = direction,
            entry      = entry,
            initial_sl = sl_price,
            current_sl = sl_price,
            peak       = entry,
            contracts  = cfg.contracts,
            stop_id    = stop_id,
            opened_at  = datetime.now(timezone.utc).isoformat(),
            trailing   = False,
            bars_held  = 0,
        )
        self.state     = "ACTIVE"
        self.buy_stop  = 0.0
        self.sell_stop = 0.0
        log.info("ACTIVE  entry=%.2f  sl=%.2f  contracts=%d", entry, sl_price, cfg.contracts)

    # ── manage active trade ───────────────────────────────────────────────────

    async def _manage(self, ts, bid, ask, conn, client, cfg) -> None:
        tr = self.trade
        if tr is None:
            self.state = "WAITING"
            return

        if not self.dry_run:
            # Check if position was closed by the exchange stop
            size = await asyncio.to_thread(client.position_size, self.pid)
            if size == 0:
                await self._reconcile_close(ts, bid, ask, conn, client, cfg)
                return

        # Update peak and ratchet trail
        if tr.direction == "BUY":
            if bid > tr.peak:
                tr.peak = bid
            profit = tr.peak - tr.entry
            if profit >= cfg.trail_activation:
                cand = round(tr.peak - cfg.trail_distance, 2)
                if cand > tr.current_sl + cfg.trail_step:
                    if self.dry_run or await asyncio.to_thread(
                        client.update_stop_order, tr.stop_id, self.pid, tr.contracts, cand
                    ):
                        log.info("TRAIL BUY %.2f -> %.2f (peak %.2f)", tr.current_sl, cand, tr.peak)
                        tr.current_sl = cand
                        tr.trailing   = True
        else:
            if ask < tr.peak:
                tr.peak = ask
            profit = tr.entry - tr.peak
            if profit >= cfg.trail_activation:
                cand = round(tr.peak + cfg.trail_distance, 2)
                if cand < tr.current_sl - cfg.trail_step:
                    if self.dry_run or await asyncio.to_thread(
                        client.update_stop_order, tr.stop_id, self.pid, tr.contracts, cand
                    ):
                        log.info("TRAIL SELL %.2f -> %.2f (peak %.2f)", tr.current_sl, cand, tr.peak)
                        tr.current_sl = cand
                        tr.trailing   = True

        # In dry-run, simulate SL hit by watching the price directly
        if self.dry_run:
            sl_hit = (tr.direction == "BUY"  and bid <= tr.current_sl) or \
                     (tr.direction == "SELL" and ask >= tr.current_sl)
            if sl_hit:
                reason = "TRAIL" if tr.trailing else "SL"
                await self._close_trade(conn, client, cfg, bid, ask, reason)

    # ── close trade ───────────────────────────────────────────────────────────

    async def _reconcile_close(self, ts, bid, ask, conn, client, cfg) -> None:
        """Called when exchange has already closed the position."""
        tr = self.trade
        assert tr is not None
        exit_price = tr.current_sl  # fallback

        if not self.dry_run:
            exit_side = "sell" if tr.direction == "BUY" else "buy"
            try:
                for f in await asyncio.to_thread(client.fills, self.pid):
                    p = float(f.get("price") or 0)
                    if p and str(f.get("side", "")).lower() == exit_side:
                        exit_price = p
                        break
            except DeltaError:
                pass

            # Cancel any residual bracket stop order so the next entry is not blocked.
            # When Delta's bracket stop closes the position, the stop order stays open.
            try:
                await asyncio.to_thread(client.cancel_all, self.pid)
                log.info("post-close cancel_all done")
            except DeltaError as exc:
                log.warning("post-close cancel_all failed: %s", exc)

        reason = "TRAIL" if tr.trailing else "SL"
        await self._close_trade(conn, client, cfg, bid, ask, reason, exit_price=exit_price)

    async def _close_trade(self, conn, client, cfg, bid, ask, reason, exit_price=None) -> None:
        tr = self.trade
        assert tr is not None

        if exit_price is None:
            exit_price = tr.current_sl

        sign      = 1.0 if tr.direction == "BUY" else -1.0
        gross_pnl = (exit_price - tr.entry) * sign * tr.contracts * CONTRACT_OZ
        fee       = FEE_PER_CONTRACT_SIDE * tr.contracts * 2
        net_pnl   = gross_pnl - fee

        log.info(
            "CLOSED %s  entry=%.2f exit=%.2f  gross=$%.4f fee=$%.4f net=$%.4f (Rs%.2f)  reason=%s",
            tr.direction, tr.entry, exit_price, gross_pnl, fee, net_pnl, net_pnl * INR_RATE, reason,
        )

        insert_trade(conn, {
            "direction":  tr.direction,
            "contracts":  tr.contracts,
            "entry":      tr.entry,
            "exit_price": exit_price,
            "initial_sl": tr.initial_sl,
            "peak":       tr.peak,
            "reason":     reason,
            "gross_pnl":  gross_pnl,
            "fee":        fee,
            "net_pnl":    net_pnl,
            "opened_at":  tr.opened_at,
            "closed_at":  datetime.now(timezone.utc).isoformat(),
        })

        self.trade     = None
        self.state     = "WAITING"
        self.buy_stop  = 0.0
        self.sell_stop = 0.0

    # ── control table ─────────────────────────────────────────────────────────

    async def _check_control(self, conn, client, cfg) -> None:
        action = get_control_action(conn)
        if not action:
            return
        clear_control(conn)
        log.info("control action: %s", action)

        if action == "stop":
            if self.state == "ACTIVE" and self.trade:
                await self._close_trade(conn, client, cfg, self.last_bid, self.last_ask, "MANUAL")
            self.state    = "STOPPED"
            self._running = False

        elif action == "start":
            if self.state == "STOPPED":
                self.state = "WAITING"

        elif action == "flatten":
            if self.state == "ACTIVE" and self.trade:
                if not self.dry_run:
                    await asyncio.to_thread(client.flatten, self.pid, cfg.contracts)
                await self._close_trade(conn, client, cfg, self.last_bid, self.last_ask, "FLATTEN")

    # ── config reload ─────────────────────────────────────────────────────────

    async def _maybe_reload_cfg(self, conn, cfg: TradingConfig) -> TradingConfig:
        import time
        now = time.monotonic()
        if now - self._last_cfg_reload < CONFIG_RELOAD_INTERVAL_S:
            return cfg
        self._last_cfg_reload = now
        row = get_config_row(conn)
        if row:
            cfg = load_trading_config(row)
            log.debug("config reloaded: contracts=%d dist=%.1f", cfg.contracts, cfg.distance_pips)
        return cfg

    # ── helpers ───────────────────────────────────────────────────────────────

    def _unrealised(self, bid: float, ask: float) -> float:
        tr = self.trade
        if tr is None:
            return 0.0
        price = bid if tr.direction == "BUY" else ask
        sign  = 1.0 if tr.direction == "BUY" else -1.0
        return (price - tr.entry) * sign * tr.contracts * CONTRACT_OZ

    def stop(self) -> None:
        self._running = False
