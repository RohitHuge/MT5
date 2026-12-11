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
    BASE_QTY, FEE_RATE, INR_RATE, PIP,
    TradingConfig, load_trading_config,
)
from db import (
    clear_control, daily_realised_pnl, get_config_row, get_control_action,
    insert_snapshot, insert_trade, upsert_state,
)
from delta_client import DeltaClient, DeltaError
from shadow_tracker import ShadowTracker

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
        self.bars_since_close = 0   # bars elapsed since last trade closed
        self.loss_streak      = 0   # consecutive losses (reset on win)
        self.last_ask        = 0.0
        self.cycles          = 0
        self.expired_count   = 0
        self._last_cfg_reload = 0.0
        self._running        = False
        self._stop_evt: asyncio.Event | None = None
        self.shadow = ShadowTracker()

    # ── main loop ────────────────────────────────────────────────────────────

    async def run(
        self,
        tick_queue: asyncio.Queue,
        conn,
        client: DeltaClient,
        cfg: TradingConfig,
        stop_evt: asyncio.Event | None = None,
    ) -> None:
        self._stop_evt = stop_evt
        self._running = True
        self.state    = "STOPPED"
        log.info("engine started  dry_run=%s  pid=%d  — waiting for Start command", self.dry_run, self.pid)
        upsert_state(conn, status="STOPPED")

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
            minute = ts // cfg.bar_resolution_secs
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
            elif self.state == "ACTIVE" and self.trade is not None:
                await self._emergency_check(bid, ask, conn, client, cfg)

            # ── write live state every tick ──────────────────────────────
            unrealised = self._unrealised(bid, ask) if self.trade else None
            upsert_state(conn,
                status           = self.state,
                bid              = bid,
                ask              = ask,
                buy_stop         = self.buy_stop  if self.state == "PENDING" else None,
                sell_stop        = self.sell_stop if self.state == "PENDING" else None,
                direction        = self.trade.direction  if self.trade else None,
                entry            = self.trade.entry      if self.trade else None,
                current_sl       = self.trade.current_sl if self.trade else None,
                peak             = self.trade.peak       if self.trade else None,
                unrealised_pnl   = unrealised,
                bars_held        = self.trade.bars_held  if self.trade else 0,
                trailing         = int(self.trade.trailing) if self.trade else 0,
                loss_streak      = self.loss_streak,
                bars_since_close = self.bars_since_close,
            )

            # ── periodic tasks ───────────────────────────────────────────
            if self.tick_count % CONTROL_CHECK_EVERY == 0:
                cfg = await self._maybe_reload_cfg(conn, cfg)
                await self._check_control(conn, client, cfg)

        log.info("engine stopped")
        upsert_state(conn, status="STOPPED")

    # ── bar close ────────────────────────────────────────────────────────────

    async def _on_bar_close(self, conn, client, cfg, bid, ask) -> None:
        if self.state in ("WAITING", "STOPPED"):
            self.bars_since_close += 1
        log.debug("bar close  state=%s  bars=%d", self.state, len(self._bar_history))

        if self.state == "ACTIVE" and self.trade:
            self.trade.bars_held += 1
            if self.trade.bars_held >= cfg.max_holding_bars:
                await self._close_trade(conn, client, cfg, bid, ask, "TIMEOUT")
                return
            closed = await self._candle_close_manage(
                conn, client, cfg, bid, ask, self.bar_high, self.bar_low,
            )
            if closed:
                return

        if self.state == "PENDING":
            bars_elapsed = self.bar_minute - self.level_bar
            if bars_elapsed >= cfg.pending_expiry_bars:
                self.expired_count += 1
                log.info("OCO expired  buy=%.2f sell=%.2f", self.buy_stop, self.sell_stop)
                self.state = "WAITING"
                self.buy_stop = self.sell_stop = 0.0

        # Feed bar to shadow strategies (always, regardless of live state)
        await asyncio.to_thread(
            self.shadow.on_bar_close,
            self.bar_high, self.bar_low,
            (self.bar_high + self.bar_low) / 2.0,
            datetime.now(timezone.utc),
            conn,
        )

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

        # Dynamic cooldown — win=5bars / loss=15bars / streak>=3 -> 30bars
        if cfg.cooldown_enabled:
            if self.loss_streak >= 3:
                cooldown = 30
            elif self.loss_streak > 0:
                cooldown = 15
            else:
                cooldown = 5
            if self.bars_since_close < cooldown:
                log.debug("cooldown %d/%d bars (streak=%d)", self.bars_since_close, cooldown, self.loss_streak)
                return

        # Weekday filter — skip Saturday
        from datetime import datetime, timezone
        now_utc = datetime.now(timezone.utc)
        if now_utc.weekday() == 5:  # Saturday
            log.debug("weekday filter: skipping arm on Saturday")
            return

        # NY session filter — 13:00–21:00 UTC (6:30 PM – 2:30 AM IST)
        if not (13 <= now_utc.hour < 21):
            log.debug("session filter: outside NY window (UTC %02d:xx)", now_utc.hour)
            return

        daily_pnl = daily_realised_pnl(conn)
        if daily_pnl <= -cfg.max_daily_loss_usd:
            log.warning("daily loss limit reached ($%.4f) — stopping", daily_pnl)
            self.state = "STOPPED"
            self._running = False
            if self._stop_evt:
                self._stop_evt.set()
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
        entry   = level
        sl_price = 0.0

        if not self.dry_run:
            guess = ask if direction == "BUY" else bid

            # Flush any stale open orders (cancel_all handles residual brackets from prior trades)
            try:
                await asyncio.to_thread(client.cancel_all, self.pid)
            except DeltaError as exc:
                log.warning("pre-entry cancel_all: %s", exc)

            # Abort if a position is already open (orphaned position from prior trade)
            size = await asyncio.to_thread(client.position_size, self.pid)
            if size != 0:
                log.warning("non-flat before entry (%d contracts) — aborting", size)
                self.state = "WAITING"
                return

            # Plain market order — NO bracket stop.
            # SL is managed entirely in software by watching the tick feed.
            # This eliminates bracket_order_position_exists errors and all bracket
            # update latency issues. When price crosses current_sl, we close with
            # a reduce_only market order directly from _manage().
            try:
                r = await asyncio.to_thread(client.place_order, {
                    "product_id": self.pid,
                    "size":       cfg.contracts,
                    "side":       direction.lower(),
                    "order_type": "market_order",
                })
                entry = float(r.get("average_fill_price") or 0) or guess
            except DeltaError as exc:
                log.error("entry failed: %s", exc)
                self.state = "WAITING"
                return

            sl_price = round(
                entry - cfg.initial_sl if direction == "BUY" else entry + cfg.initial_sl, 2
            )
            log.info("LIVE fill entry=%.2f sl=%.2f (slippage %.2f pips)",
                     entry, sl_price, abs(entry - guess) / PIP)
        else:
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
            stop_id    = 0,   # no exchange-side stop order
            opened_at  = datetime.now(timezone.utc).isoformat(),
            trailing   = False,
            bars_held  = 0,
        )
        self.state     = "ACTIVE"
        self.buy_stop  = 0.0
        self.sell_stop = 0.0
        log.info("ACTIVE  entry=%.2f  sl=%.2f  contracts=%d", entry, sl_price, cfg.contracts)

    # ── candle-close SL + trail (fires once per 5m bar) ─────────────────────────

    async def _candle_close_manage(
        self, conn, client, cfg, bid, ask, bar_high: float, bar_low: float,
    ) -> bool:
        """Check SL and update trail using completed candle H/L. Returns True if trade closed."""
        tr = self.trade
        assert tr is not None

        # SL check — uses bar_low/bar_high to match backtest candle-close logic
        sl_hit = (tr.direction == "BUY"  and bar_low  <= tr.current_sl) or \
                 (tr.direction == "SELL" and bar_high >= tr.current_sl)

        if sl_hit:
            exit_price = tr.current_sl
            reason = "TRAIL" if tr.trailing else "SL"

            if not self.dry_run:
                close_side = "sell" if tr.direction == "BUY" else "buy"
                try:
                    cr = await asyncio.to_thread(client.place_order, {
                        "product_id":  self.pid,
                        "size":        tr.contracts,
                        "side":        close_side,
                        "order_type":  "market_order",
                        "reduce_only": True,
                    })
                    exit_price = float(cr.get("average_fill_price") or 0) or exit_price
                    log.info("SL close filled @ %.2f", exit_price)
                except DeltaError as exc:
                    if "no_position_for_reduce_only" in str(exc):
                        log.warning("no_position_for_reduce_only: Delta is flat, reconciling")
                    else:
                        log.error("SL close failed: %s — retrying next bar", exc)
                        return False

            await self._close_trade(conn, client, cfg, bid, ask, reason, exit_price=exit_price)
            return True

        # Trail update — uses bar_high/bar_low to match backtest
        if tr.direction == "BUY":
            new_peak = max(tr.peak, bar_high)
            if new_peak > tr.peak:
                tr.peak = new_peak
            if tr.peak - tr.entry >= cfg.trail_activation:
                cand = round(tr.peak - cfg.trail_distance, 2)
                if cand > tr.current_sl + cfg.trail_step:
                    log.info("TRAIL BUY %.2f -> %.2f (peak %.2f)", tr.current_sl, cand, tr.peak)
                    tr.current_sl = cand
                    tr.trailing   = True
        else:
            new_peak = min(tr.peak, bar_low)
            if new_peak < tr.peak:
                tr.peak = new_peak
            if tr.entry - tr.peak >= cfg.trail_activation:
                cand = round(tr.peak + cfg.trail_distance, 2)
                if cand < tr.current_sl - cfg.trail_step:
                    log.info("TRAIL SELL %.2f -> %.2f (peak %.2f)", tr.current_sl, cand, tr.peak)
                    tr.current_sl = cand
                    tr.trailing   = True

        return False

    # ── emergency tick check (flash crash guard, configurable multiplier) ────────

    async def _emergency_check(self, bid, ask, conn, client, cfg) -> None:
        """Fires on every tick but only acts when price moves cfg.emergency_multiplier×
        initial SL distance from entry.  Increase the multiplier (via /api/config) to
        widen the guard and let normal BTC volatility pass through to bar-close SL."""
        tr = self.trade
        if tr is None:
            return
        if cfg.emergency_multiplier <= 0:
            return  # 0 = fully disabled
        threshold = abs(tr.entry - tr.initial_sl) * cfg.emergency_multiplier
        emergency_hit = (
            (tr.direction == "BUY"  and bid <= tr.entry - threshold) or
            (tr.direction == "SELL" and ask >= tr.entry + threshold)
        )
        if not emergency_hit:
            return

        exit_price = bid if tr.direction == "BUY" else ask
        log.warning(
            "EMERGENCY SL at %.2f (%.1fx initial distance = %.2f pips)",
            exit_price, cfg.emergency_multiplier, threshold / 0.5,
        )

        if not self.dry_run:
            try:
                cr = await asyncio.to_thread(client.place_order, {
                    "product_id":  self.pid,
                    "size":        tr.contracts,
                    "side":        "sell" if tr.direction == "BUY" else "buy",
                    "order_type":  "market_order",
                    "reduce_only": True,
                })
                exit_price = float(cr.get("average_fill_price") or 0) or exit_price
            except DeltaError as exc:
                log.error("emergency close failed: %s", exc)
                return

        await self._close_trade(conn, client, cfg, bid, ask, "EMERGENCY", exit_price=exit_price)

    # ── close trade ───────────────────────────────────────────────────────────

    async def _reconcile_close(self, ts, bid, ask, conn, client, cfg) -> None:
        """Safety net: called if exchange closed the position externally (manual close, liquidation)."""
        tr = self.trade
        assert tr is not None
        exit_price = bid if tr.direction == "BUY" else ask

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
            try:
                await asyncio.to_thread(client.cancel_all, self.pid)
            except DeltaError:
                pass

        log.warning("external close detected — reconciling at %.2f", exit_price)
        reason = "TRAIL" if tr.trailing else "SL"
        await self._close_trade(conn, client, cfg, bid, ask, reason, exit_price=exit_price)

    async def _close_trade(self, conn, client, cfg, bid, ask, reason, exit_price=None) -> None:
        tr = self.trade
        assert tr is not None

        if exit_price is None:
            exit_price = tr.current_sl

        sign      = 1.0 if tr.direction == "BUY" else -1.0
        pips      = (exit_price - tr.entry) * sign / PIP
        gross_pnl = pips * PIP * BASE_QTY * tr.contracts
        notional  = tr.entry * BASE_QTY * tr.contracts
        fee       = notional * FEE_RATE * 2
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

        self.bars_since_close = 0
        if net_pnl >= 0:
            self.loss_streak = 0
        else:
            self.loss_streak += 1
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
            if self._stop_evt:
                self._stop_evt.set()

        elif action == "start":
            if self.state == "STOPPED":
                self.state = "WAITING"

        elif action == "flatten":
            if self.state == "ACTIVE" and self.trade:
                if not self.dry_run:
                    await asyncio.to_thread(client.flatten, self.pid, cfg.contracts)
                await self._close_trade(conn, client, cfg, self.last_bid, self.last_ask, "FLATTEN")

        elif action == "force_arm":
            self.loss_streak      = 0
            self.bars_since_close = 999
            if self.state == "STOPPED":
                self.state = "WAITING"
            log.info("force_arm: cooldown reset — arms at next bar close")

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
        pips = (price - tr.entry) * sign / PIP
        return pips * PIP * BASE_QTY * tr.contracts

    def warmup(self, raw_bars: list[dict], cfg) -> None:
        """Replay historical bars to rebuild Donchian history and shadow state.

        Called once at startup before the tick loop begins.  raw_bars must be
        sorted oldest→newest and must NOT include the current incomplete bar.
        Shadow strategies run their full step() logic so bsc/streak/bar_history
        are all reconstructed — no DB writes happen (on_bar_close is not called).
        """
        for bar in raw_bars:
            h  = float(bar["high"])
            l  = float(bar["low"])
            c  = float(bar["close"])
            dt = datetime(
                *__import__("time").gmtime(int(bar["time"]))[:6],
                tzinfo=timezone.utc,
            )

            self._bar_history.append((h, l))
            while len(self._bar_history) > cfg.midpoint_bars:
                self._bar_history.popleft()

            for s in self.shadow.strategies:
                s.step(h, l, c, dt)

        log.info(
            "warmup: %d bars replayed  history=%d  streak=%d  bsc=%d",
            len(raw_bars),
            len(self._bar_history),
            self.loss_streak,
            self.bars_since_close,
        )

    def stop(self) -> None:
        self._running = False
