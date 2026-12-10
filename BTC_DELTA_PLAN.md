# BTC OCO Bot — Delta Exchange Build Plan

**Instrument:** BTCUSD Perpetual (linear, USD-settled)  
**Strategy:** OCO dual-stop breakout on 5-minute candle closes  
**Account:** Small capital — Rs 1,500–2,000 starting (~$17–24)  
**Target:** Rs 100–200 / day  
**Stack:** Python trader · FastAPI api · React ui · SQLite · Docker Compose

---

## Backtest Foundation (60 days, real Delta prod API data)

| Variant | Win Rate | Net (30d) | Notes |
|---|---|---|---|
| Baseline (10-bar cooldown) | 73.2% | $182 | No filters |
| NY session only (13:00–21:00 UTC) | 76.5% | +18% | Best single filter |
| Weekday only (Mon–Fri) | 77.8% | Eliminates 5 losing days | All losses were Sat/Sun |
| **Dynamic cooldown** (win=5/loss=15/streak3=30) | **78.4%** | **Best risk-adjusted** | ← recommended |
| NY + weekday + dynamic cooldown | 79.1% | — | Full combo |

**Critical design rule:** Backtest used 5m OHLC candles. Live must match exactly.
SL and trailing are checked **only at candle close** — not on every tick. This is
what produced the 78.5% WR. Tick-level SL kills trades that the backtest survived
(wick touches SL mid-candle, then price recovers and closes profitable).

---

## Phase Status (as of 2026-12-10)

```
[✅] Phase 1  — Config constants (PIP, BASE_QTY, FEE_RATE, bar_resolution_secs)
[✅] Phase 2  — DB schema migration (bar_resolution_secs, cooldown_bars columns)
[✅] Phase 3  — Engine: 5m bar resolution + correct BTC P&L formula
[✅] Phase 4  — Engine: dynamic cooldown + NY session + Saturday filter
[🔄] Phase 4B — Engine: candle-close SL + candle-close trail  ← NEXT
[🔄] Phase 5  — DRY_RUN validation (running on Coolify, ticks confirmed)
[ ]  Phase 6  — Testnet live orders (20+ trades, WR ≥ 55%)
[ ]  Phase 7  — Production (1 → 10 → 50 contracts)
```

---

## Repository Layout

```
E:\PROJECTS\MT5-delta\
  trader/     engine.py  config.py  db.py  delta_ws.py  delta_client.py  main.py
  api/        main.py  db.py  models.py
  ui/         src/  Dockerfile  nginx.conf
  docker-compose.yml
  .env.example.delta
```

**Live deployment:** https://deltaapi.qdeploy.online  
**Branch:** feat/delta-exchange → auto-deploys on push via Coolify

---

## Phase 4B — Candle-Close SL + Candle-Close Trail

**File:** `trader/engine.py`  
**Goal:** Move all SL and trailing logic from per-tick to per-bar-close.
This makes live execution identical to the backtest, eliminating wick-induced
premature exits that the backtest never experienced.

### Why this matters

```
Mid-candle wick scenario:
  bar_high: 50,300  bar_low: 49,850  bar_close: 50,200
  SL at:    49,900

Backtest (candle-close SL): bar_low=49,850 < SL=49,900 → CLOSE at 49,900
Tick-level SL (current):    tick at 49,850 fires SL mid-candle → CLOSE at 49,870 (slippage)

Result difference: same close, but tick SL also closes trades the backtest
would have kept open (when bar_low briefly touches SL then bar_close recovers above it).
```

The fix: check `bar_low` / `bar_high` at **candle close**, not every tick.

### P4B-T1 — Track bar High and Low during each candle

`self.bar_high` and `self.bar_low` are already tracked in the tick loop:
```python
self.bar_high = max(self.bar_high, mid)
self.bar_low  = min(self.bar_low,  mid)
```
No change needed. These become the candle's H/L at close.

### P4B-T2 — Remove per-tick SL/trail management

In the tick loop inside `run()`, **remove** the ACTIVE state dispatch:
```python
# REMOVE THIS:
elif self.state == "ACTIVE":
    await self._manage(ts, bid, ask, conn, client, cfg)
```

Replace with emergency-only tick check (flash crash guard):
```python
elif self.state == "ACTIVE" and self.trade is not None:
    await self._emergency_check(bid, ask, conn, client, cfg)
```

### P4B-T3 — Add candle-close SL + trail in `_on_bar_close()`

After the PENDING expiry check, before `_arm_oco()`, add:

```python
if self.state == "ACTIVE" and self.trade is not None:
    tr = self.trade
    closed = await self._candle_close_manage(
        conn, client, cfg, bid, ask,
        self.bar_high, self.bar_low,   # just-completed candle's H/L
    )
    if closed:
        return
```

### P4B-T4 — Implement `_candle_close_manage()`

```python
async def _candle_close_manage(
    self, conn, client, cfg, bid, ask, bar_high, bar_low
) -> bool:
    """Check SL and update trail at candle close. Returns True if trade closed."""
    tr = self.trade
    assert tr is not None

    # ── SL check using candle High/Low (matches backtest) ─────────────────
    sl_hit = (tr.direction == "BUY"  and bar_low  <= tr.current_sl) or \
             (tr.direction == "SELL" and bar_high >= tr.current_sl)

    if sl_hit:
        exit_price = tr.current_sl   # assume fill at SL (backtest assumption)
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
            except DeltaError as exc:
                if "no_position_for_reduce_only" in str(exc):
                    log.warning("position already flat — reconciling")
                else:
                    log.error("SL close failed: %s — retrying next bar", exc)
                    return False

        await self._close_trade(conn, client, cfg, bid, ask, reason, exit_price=exit_price)
        return True

    # ── Trail update using candle High/Low ────────────────────────────────
    if tr.direction == "BUY":
        new_peak = max(tr.peak, bar_high)
        if new_peak > tr.peak:
            tr.peak = new_peak
        profit = tr.peak - tr.entry
        if profit >= cfg.trail_activation:
            cand = round(tr.peak - cfg.trail_distance, 2)
            if cand > tr.current_sl + cfg.trail_step:
                log.info("TRAIL BUY %.2f -> %.2f (peak %.2f)", tr.current_sl, cand, tr.peak)
                tr.current_sl = cand
                tr.trailing   = True
    else:
        new_peak = min(tr.peak, bar_low)
        if new_peak < tr.peak:
            tr.peak = new_peak
        profit = tr.entry - tr.peak
        if profit >= cfg.trail_activation:
            cand = round(tr.peak + cfg.trail_distance, 2)
            if cand < tr.current_sl - cfg.trail_step:
                log.info("TRAIL SELL %.2f -> %.2f (peak %.2f)", tr.current_sl, cand, tr.peak)
                tr.current_sl = cand
                tr.trailing   = True

    return False
```

### P4B-T5 — Add emergency tick-level check (flash crash only)

```python
async def _emergency_check(self, bid, ask, conn, client, cfg) -> None:
    """Fires only on catastrophic price moves (2× initial SL). Protects against
    flash crashes and exchange outages. NOT part of normal SL logic."""
    tr = self.trade
    if tr is None:
        return
    emergency_distance = tr.initial_sl * 2.0
    emergency_hit = (
        (tr.direction == "BUY"  and bid <= tr.entry - emergency_distance) or
        (tr.direction == "SELL" and ask >= tr.entry + emergency_distance)
    )
    if emergency_hit:
        log.warning("EMERGENCY SL at %.2f (2× initial distance)", bid if tr.direction == "BUY" else ask)
        exit_price = bid if tr.direction == "BUY" else ask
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
```

### P4B-T6 — Verify in DRY_RUN

After implementing, restart the DRY_RUN. Confirm in logs:
- No `TRAIL` or `SL` events appear between bar closes
- `TRAIL` events appear only immediately after `bar close` log lines
- Emergency SL never fires in normal conditions

### Design decision — no Delta native trailing stop

Delta Exchange supports server-side trailing stops (via `trail_amount` field on
`stop_market_order`). These are **not used** in this strategy because:
- Delta's trailing fires on Mark Price ticks (200+ per 5m candle)
- Backtest checked SL only at candle close — a fundamentally different frequency
- Using Delta's tick-level trail would cause more SL hits than the backtest predicted
- The wick-tolerance that produced 78.5% WR requires candle-close SL checking

For crash protection, the emergency check at 2× SL replaces the need for
server-side stops. If the bot crashes, `flatten.py` can be run manually.

---

## Phase 5 — DRY_RUN Validation (in progress)

**Deployment:** Coolify → https://deltaapi.qdeploy.online  
**Status:** Ticks confirmed flowing. Bar closes confirmed. ARM not yet observed (needs 25+ min from start).

### Checklist
- [✅] Bot starts cleanly (`env=prod dry_run=True`)
- [✅] Real BTCUSD ticks flowing (bid/ask updating)
- [✅] Start command processed via API
- [✅] 5m bar closes firing (`bar close state=WAITING bars=N`)
- [✅] AUTO_START=true env var added (survives Coolify redeploys)
- [ ]  First ARM event observed (PENDING state, buy_stop/sell_stop populated)
- [ ]  First simulated fill logged (`[DRY] simulated fill entry=X sl=Y`)
- [ ]  First simulated close logged (`CLOSED BUY entry=X exit=Y net=$Z`)
- [ ]  P&L math correct (verify manually against formula)
- [ ]  Candle-close SL confirmed (no SL events between bar closes)
- [ ]  Run 24h+ without crash

---

## Phase 6 — Testnet Live Orders

**Gate:** Phase 5 complete + Phase 4B implemented and confirmed in DRY_RUN.

### Steps
1. Add testnet API keys to Coolify env
2. Set `DELTA_ENV=testnet`, `DRY_RUN=false`
3. Confirm `BTCUSD` product_id on testnet via `/v2/products/BTCUSD`
4. Watch first live fill: `LIVE fill entry=X sl=Y (slippage Z pips)`
5. Watch first live SL: order fires at candle close, position goes flat
6. Run 48h minimum, minimum 20 trades

**Pass gate:** WR ≥ 55% over 20 trades, no orphaned positions, no double-closes.

---

## Phase 7 — Production

**Gate:** Phase 6 complete, 20+ testnet trades, WR ≥ 55%.

### Scaling ladder
```
contracts=1   → validation   (first 30 trades — confirm execution, not P&L)
contracts=10  → calibration  (trades 31–130, WR check at each 10-trade block)
contracts=50  → target run   (trades 130+, WR ≥ 60%)
contracts=100 → aggressive   (only if WR ≥ 65% over 200 trades)
```

Never jump more than 5× at once. Never scale during a drawdown streak (3+ losses).  
Scale up via `PATCH /api/config {"contracts": N}` — takes effect within 60 seconds.

---

## Security Constraints (non-negotiable)

1. Never commit `.env` — API keys in Coolify env vars only
2. `contracts` ≤ 10 until 50+ live trades validated
3. Always leave account flat — `scripts/delta_flatten.py` if interrupted
4. `DRY_RUN=true` for every first run in a new environment
5. `DELTA_API_KEY` / `DELTA_API_SECRET` never in repo

---

*Plan last updated: 2026-12-10*  
*Backtest basis: 60 days real BTCUSD 5m data from Delta prod API (Oct–Dec 2026)*
