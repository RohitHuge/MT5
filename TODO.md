# OCO — Remaining Work

**Updated:** 2026-11-22 · **Branch:** `main`

Legend: `[ ]` todo · `[~]` in progress · `[x]` done · `[!]` blocked

---

## 1. Verify on your local MT5 (in progress)

- [x] Copy `OCO_Strategy.mq5` + `oco/*.mqh` to `MQL5\Experts\`
- [x] Add `OCO_Tester.mq5` (no DLL imports) and copy to `MQL5\Experts\`
- [ ] Compile in MetaEditor (F7) → expect 0 errors
- [ ] Warm up XAUUSD M1 history (scroll back a few days)
- [ ] Strategy Tester → **Visualize** → 1 day, real ticks, **Expert = `OCO_Tester`**
- [ ] Watch: 2 pendings placed → one triggers → **sibling cancelled on same tick**
- [ ] Watch: SL ratchets toward price, never backwards, never below entry on a BUY
- [ ] Check `Common\Files\oco_trades.csv` → `final_sl != initial_sl` on most rows

---

## 2. Dry-run (paper trading) mode — approved, not built

- [ ] Add `input bool InpDryRun = false` to `OCO_Strategy.mq5`
- [ ] Add virtual order/position book to `COcoStrategy`
- [ ] Branch in `PlacePending()` (l.907) — record virtual leg instead of `OrderSend`
- [ ] Branch in `CancelOrder()` (l.944) — drop virtual leg
- [ ] Branch in `ModifySL()` (l.957) — update virtual SL
- [ ] Branch in `CloseVolume()` (l.975) — close virtual position, compute P&L
- [ ] Rework `CheckPending()` (l.694) — trigger from live Ask/Bid, not `OrderSelect`
- [ ] Rework `ManageTrade()` (l.766) — read virtual position, not `PositionSelectByTicket`
- [ ] Draw chart objects (`OBJ_HLINE` for legs/SL, `OBJ_ARROW` for fills)
- [ ] Live `Comment()` panel: state, legs, entry, current SL, peak
- [ ] Tag CSV rows `DRY` so they never mix with real runs
- [ ] Compile on VPS, confirm 0 errors, deploy to local terminal

**Known limits:** cannot test broker rejections (`stops_level`, requotes, market closed) and assumes zero slippage. Use for behaviour, not P&L.

---

## 3. Parameter validation (unfinished)

- [x] First sweep (75 combos, Nov 19) — best 1.47 PF
- [x] Cross-day validation → **collapsed to 0.27–0.79** (overfitted)
- [x] Root cause found: `initial_sl=80` vs `trail=5` → avg win $1.09, avg loss $8.02 → needs 88% win rate
- [x] Corrected-geometry test in MQL5 real ticks (9 combos × 4 days)

**Current best (MQL5 real ticks, 4 days):**
```
D  sl30 act25 trail80   3/4 days   PF 1.32   net +59.20   151 trades   win 28.5%   avgW 8.61   avgL -2.91
```

- [ ] Extend config D across **20–30 days** (real ticks) — must stay positive on ≥60% of days
- [ ] Test D's neighbourhood: `sl 30/35/40` × `trail 70/80/90/100` × `act 20/25/30`
- [ ] Confirm it's a **plateau**, not a spike
- [ ] Add `min_atr_pips = 8–10` gate (skip ranging hours — likely D's losing day)
- [ ] Try two-stage trail: lock breakeven at +15, loosen to 50+ once profit > 25
- [ ] Decide target: **positive expectancy + bounded worst day**, not "profit every day"

---

## 4. Test-harness defects found (do not repeat)

- [x] Python replay had **look-ahead bias** — updated trail from `bar.high`, then tested `bar.low` against the *new* SL
- [x] Even "conservative" bar replay is optimistic vs real ticks
- [ ] **Rule: only trust numbers from the MQL5 tester with real ticks.** Python is for fast exploration only.
- [ ] `matrix.py` / `verify_strategy.py` — mark clearly as exploratory, add a warning header

---

## 5. MT5 tester quirks (already hit, documented)

- [x] `DLL loading is not allowed` → `BridgeServer.mqh` imports `ws2_32.dll`, and MQL5 resolves imports at **global init**, so the tester refuses to load. Fixed with `experts/OCO_Tester.mq5` (same strategy, no server, zero DLL imports). Runner now uses `OCO_Tester`.
- `FromDate == ToDate` → **"tester didn't start"**. Always use a 2-day range.
- `ExpertParameters=` in the ini → tester hangs. Runner writes the `.set` into `MQL5\Profiles\Tester` instead.
- A failed run can wedge the next one → `wineserver -k` + kill `metatester64` between runs.
- `Optimization=1/2` in headless config ini → not supported in this build.
- Testing stops the live terminal (`STOP_LIVE=1`), which makes `oco-control` log `ea_error` warnings. Expected, not a fault.

---

## 6. Production hardening (not started)

- [ ] systemd unit for **Xvfb** (auto-start on boot)
- [ ] systemd unit for **MT5 terminal** with `MT5_START_INI` so 8002 + 8003 both return after reboot
- [ ] Reboot test: verify `/health` on 8002, 8003, 8090, 8091 without manual steps
- [ ] Rotate `OCO_API_TOKEN` and `BACKTEST_API_TOKEN` (currently in shell history)
- [ ] Move `backtest-runner` off the live VPS or use a portable second MT5 instance (currently causes ~40 s downtime per backtest)

---

## 7. Phase 6 leftovers (dashboard)

- [x] `/api/oco/*` proxy routes + `OcoLive` page
- [x] `BACKTEST_RUNNER_URL` routing for OCO backtests
- [x] Deleted `services/strategy-oco/`
- [x] Coolify deploy + DB self-init fix (`064af21`)
- [ ] OCO Live page: verify arm/disarm + config save against the real MT5 VPS
- [ ] Backtest page: confirm an OCO run from the browser returns trades
- [ ] Mirror closed OCO trades into Postgres `real_trades` (optional, read-only)

---

## 8. Eventually

- [ ] Live OCO on the MT5 VPS, `InpLots=0.01`, one cycle, supervised
- [ ] Session profiles (`session_profiles.json`) once per-session behaviour is understood
- [ ] Only after ≥1 month of consistent demo results

---

## 9. Delta Exchange live path (in progress)

Primitives verified on testnet (2026-12-03): auth + signing, market entry, exchange-side
stop via `bracket_stop_loss_price`, **moving a stop** via `PUT /v2/orders`, close, flat
reconciliation. Balance $99.99625 after three probe trades.

- [x] Auth + HMAC signing against testnet
- [x] Market entry with bracket stop
- [x] Stop ratchet (`PUT /v2/orders` with `id`+`product_id`+`size`+`stop_price`) — this is what trailing needs
- [x] Close + reconcile flat
- [x] Clock sync (`DeltaClient.sync_clock`) + one retry on `expired_signature`
- [x] `finally`-guaranteed flatten in `delta_live_testnet.py`
- [x] IP whitelist fixed (`106.192.114.22`)
- [x] **15-min live testnet session — PASSED** (2026-12-03)
- [x] Single-instance lock (port 45999) — two engines on one account fight over the position
- [x] Shutdown flatten now recorded as a trade (was silently dropped from the summary)
- [ ] Measure real fill slippage on production book (testnet book is synthetic)
- [ ] Paper/dry-run mode (`InpDryRun`) for the MQL5 EA — still open, see §2

**15-min testnet session result** (`runs/live_20261203_150446.log`):
```
554 ticks · avg spread $0.026 · 2 cycles armed · 2 trades · 2/2 trailed
trade 1  BUY  3654.81 -> 3658.23  4 ratchets  +$0.1005
trade 2  BUY  3659.79 -> ~3667.1  8 ratchets  +$0.2493  (flattened at shutdown)
net +$0.3498    balance 99.74959 -> 100.09939   (Rs +29.98)
```

**Cost model — this is the number that matters:**
- Taker fee = **$0.00038706 per contract per side** → $0.0294 round trip at 38 contracts.
- P&L = `price_move × contracts × 0.001` → $0.038 per $1.00 of gold at 38 contracts.
- **Breakeven = $0.77 of gold movement per trade, regardless of size** (fees and P&L both scale with contracts).
- Any config whose average win is under ~$0.80 per trade is structurally negative on Delta. The MQL5
  backtest numbers (config D avg win $8.61) must be re-checked against this, because MT5 has no
  per-contract commission modelled this way.

**Delta API facts (verified, do not re-learn):**
- `stop_loss_order` is **not** a valid `order_type` — only `limit_order` / `market_order`. Stops exist only inside a bracket.
- The bracket stop is computed from the *pre-trade* price, so after a fill you must `PUT` the stop to `fill ± sl_distance` or the risk differs per trade.
- `GET /v2/positions` returns a **bare dict** (not a list) when there is one position, and a zero-size dict when flat.
- Signing needs `timestamp` within a few seconds of server time; a slow link can trip `expired_signature` even with a correct clock.

---
