# OCO Strategy — MQL5-Only Implementation Plan

**Decision:** the entire OCO strategy lives in MQL5. MT5 Strategy Tester is the backtest, running the same `.ex5` as live. Python is control/telemetry/backtest-orchestration only — it never makes trading decisions.

**Instrument:** XAUUSD · **Timeframe:** M1 · **Account:** Vantage demo `26396767` first.

---

## Status (2026-11-22)

| Phase | Status | Notes |
|---|---|---|
| 0 | ✅ | hedging, GMT+0 server, real-tick tester runs |
| 1 | ✅ | EA scaffolding compiles, tester guard |
| 2 | ✅ | OCO pair, sibling cancel, trailing, partial, timeout, CSV, rehydrate |
| 3 | ✅ | tester.ini/run scripts, determinism PASS, NY session pass |
| 4 | ✅ | `/strategy/state`, enable/disable, config GET/POST, orders/history |
| 5 | ✅ | oco-control on MT5 VPS (systemd, Tailscale-bound, SQLite, token) |
| 6 | 🟡 | compose fixed + old service deleted; runner/UI/Coolify deploy pending |
| 7 | ⬜ | session sweep, profiles, shadow, live |
| — | 🟡 | terminal/Xvfb systemd autostart still pending; OCO not yet on 8002 |

---

## Phase 0 — Prerequisites (½ day)

| # | Task | Detail | Done when |
|---|---|---|---|
| 0.1 | Confirm margin mode | Demo logs show hedging. Tester must use the same mode. | Tester and live both hedging |
| 0.2 | Check tick history | Verify Vantage provides "real ticks" for XAUUSD for the target range in the tester. | Model 4 runs without missing-tick errors |
| 0.3 | Confirm server time offset | `TimeTradeServer() - TimeGMT()`. Session logic must convert to UTC. | Offset documented |
| 0.4 | Choose compile workflow | `MetaEditor64.exe /compile:Z:\root\...\OCO_Strategy.mq5 /log` (already works) | 0 errors from CLI |

---

## Phase 1 — EA scaffolding (compile-able skeleton)

Files (under the Wine prefix `MQL5/`):

```
Include/Oco/OcoTypes.mqh      enums, structs
Include/Oco/OcoConfig.mqh     StrategyConfig + defaults + Load/Save
Include/Oco/OcoStrategy.mqh   COcoStrategy class
Include/Oco/BridgeServer.mqh  HTTP server class (moved from MT5Bridge)
Experts/OCO_Strategy.mq5      entry points + wiring
```

| # | Task | Detail | Done when |
|---|---|---|---|
| 1.1 | `OcoTypes.mqh` | `ENUM_OCO_STATE {DISARMED,WAITING,ARMING,PENDING,ACTIVE,CLOSED,ERROR}`, `struct Leg`, `struct LiveTrade`, `struct ClosedTrade`, `enum ExitReason` | Compiles |
| 1.2 | `OcoConfig.mqh` | `struct StrategyConfig` with every tunable + `Load()`, `Save()`, `Validate()`. Persist to `FILE_COMMON\oco_config.json` | Load→Save round-trip identical |
| 1.3 | `OcoStrategy.mqh` | `class COcoStrategy` with `Init/OnTick/OnTradeTransaction/OnDeinit`, empty handlers, state fields | Compiles, no behaviour |
| 1.4 | `BridgeServer.mqh` | Refactor socket/HTTP code from `experts/MT5Bridge.mq5` into `class CBridgeServer`; keep existing endpoints | Existing `/health` still works live |
| 1.5 | `OCO_Strategy.mq5` | `#include` all four, declare globals, wire handlers; inputs as defaults only | `.ex5` builds, attaches to XAUUSD M1 |
| 1.6 | Tester guard | `if(!MQLInfoInteger(MQL_TESTER)) server.Start(8002);` and skip `OnTimer` polling in tester | Tester runs without binding 8002 |

**Acceptance:** one `.ex5`, compiles from CLI, runs in both live and tester with zero strategy behaviour yet.

---

## Phase 2 — Strategy core (no HTTP)

| # | Task | Detail | Done when |
|---|---|---|---|
| 2.1 | Config fields | `distance_pips, initial_sl_pips, trail_activation_pips, trail_distance_pips, trail_step_pips, use_atr_trail, trail_atr_multiplier, atr_period, trail_tighten_after_bars, trail_tighten_step_pips, trail_min_distance_pips, hard_tp_pips, partial_tp_pips, partial_close_pct, max_holding_bars, cooldown_bars, session_filter, trend_filter, ema_fast, ema_slow, min_atr_pips, lots, reference_method, magic` | All validated in `Validate()` |
| 2.2 | Session/clock | Convert server time to UTC; classify TOKYO/LONDON/NEW_YORK/OVERLAP using DST-aware windows; expose `minutes_since_open` | Unit check against known times |
| 2.3 | Reference price | `last_close`, `midpoint`, `vwap_approx`, `previous_bar_high_low_mid` over closed M1 bars | Values match hand calc |
| 2.4 | Cycle state machine | `WAITING → ARMING → PENDING → ACTIVE → CLOSED`; cooldown; filters gate arming | Logs every transition |
| 2.5 | Place OCO pair | `TRADE_ACTION_PENDING`, `ORDER_TYPE_BUY_STOP`/`SELL_STOP`, `ORDER_FILLING_RETURN`, GTC; validate `stops_level`; same `group` id in comment | Tester shows two pendings |
| 2.6 | Instant sibling cancel | `OnTradeTransaction`: on `DEAL_ADD` entry for an OCO magic, remove the other leg via `TRADE_ACTION_REMOVE`; capture position ticket from deal | Sibling gone within same tick |
| 2.7 | Trailing SL | `OnTick`: peak/lowest; activation; fixed or ATR distance; step; decay tightening; `TRADE_ACTION_SLTP`; respect `stops_level`/`freeze_level`; ratchet only | SL moves up/down only when threshold met |
| 2.8 | Hard TP / partial / timeout | Set TP on entry if `hard_tp_pips>0`; one partial close at `partial_tp_pips`; market close at `max_holding_bars` | Each path covered in tester |
| 2.9 | Trade recorder + CSV | On close, append row to `FILE_COMMON\oco_trades.csv`: ticket, direction, entry, initial_sl, final_sl, peak, exit, reason, lots, gross, commission, net, opened_at, closed_at, bars_held | CSV readable and complete |
| 2.10 | Restart rehydrate | Rebuild legs/positions from `OrdersTotal`/`PositionsTotal` by magic/comment on `OnInit` | Restart mid-cycle resumes |

**Acceptance:** tester on a short XAUUSD M1 window shows pair placement, sibling cancel, trailing ratchet, and correct CSV rows.

---

## Phase 3 — Tester readiness

| # | Task | Detail | Done when |
|---|---|---|---|
| 3.1 | `tester.ini` template | Expert, Symbol, Period=M1, Model=4, FromDate/ToDate, Deposit, ShutdownTerminal, Report | Runs headless |
| 3.2 | Run script | `scripts/run_tester.sh` (wine) + PowerShell equivalent for local PC | One command → report + CSV |
| 3.3 | Short validation | 1 day and 1 week with real ticks; inspect sibling cancel + trailing | Expected trades |
| 3.4 | Session pass | Run with `session_filter` per session; confirm no cycles outside filter | Counts match |
| 3.5 | Determinism | Same inputs + range twice → identical CSV | Byte-identical trades |

**Acceptance:** reproducible, real-tick backtests for XAUUSD M1.

---

## Phase 4 — Live control surface (HTTP, additive)

| # | Endpoint | Detail |
|---|---|---|
| 4.1 | `GET /strategy/state` | state, cycle id, legs, active position, current SL, peak, trail-active, enabled |
| 4.2 | `POST /strategy/enable` / `disable` | sets an `enabled` flag; disable stops new cycles, keeps managing open |
| 4.3 | `GET /config`, `POST /config` | returns/updates `StrategyConfig`; persists to JSON; validates; refuses unsafe changes mid-cycle unless `force=true` |
| 4.4 | `GET /orders`, `GET /positions` | filter by OCO magic only |
| 4.5 | `GET /history?from=&to=` | closed deals for this magic |
| 4.6 | `GET /health` | terminal connected, tester=false, config version |

**Acceptance:** curl-driven enable/disable/config/state on demo; no regressions to existing bridge endpoints.

---

## Phase 5 — Python control/telemetry (MT5 VPS)

| # | Task | Detail | Done when |
|---|---|---|---|
| 5.1 | `services/oco-control/` | Small FastAPI service, no strategy logic; httpx → `localhost:8002` | Container builds |
| 5.2 | SQLite | WAL; tables `config`, `state_snapshots`, `trades`, `events`; single writer | Restart-safe |
| 5.3 | Poll loop | every 1–2 s pull `/strategy/state` + `/history`; write deltas | UI sees state |
| 5.4 | API for srv | `GET /state`, `/trades`, `/events`, `POST /enable|disable|config` (bearer token) | Dashboard can read |
| 5.5 | Network | bind `:8090`, UFW allow only `tailscale0`; token in env | Public access refused |

---

## Phase 6 — Backtest orchestration + dashboard

| # | Task | Detail | Done when |
|---|---|---|---|
| 6.1 | `services/backtest-runner/` | Accept POST `{symbol,timeframe,from,to,params}`; write `tester.ini`; run wine tester; wait; read CSV | Returns trades |
| 6.2 | Metrics | reuse `_compute_backtest_metrics` shape | Same metric keys |
| 6.3 | Dashboard routing | `dashboard/app.py`: for `oco-dual-stop`, proxy to `BACKTEST_RUNNER_URL` instead of `strategy-*:8080` | Backtest works |
| 6.4 | Delete old service | remove `services/strategy-oco/` + its compose block; keep `oco-dual-stop` in dashboard seeding | No dangling refs |
| 6.5 | UI | expand OCO param fields; add `OcoLive` page reading `/api/oco/*` | Params + live view |
| 6.6 | Runner placement | run on PC or separate host, **not** on the 1 vCPU live VPS | Live terminal unaffected |

---

## Phase 7 — Parameter study and go-live

| # | Task | Detail | Done when |
|---|---|---|---|
| 7.1 | Data range | Confirm real-tick coverage; export/keep M1/tick history | Range agreed |
| 7.2 | Session sweep | Optimize per session (or run separate passes with session filter); require min trades, DD, consecutive-loss limits | Table per session |
| 7.3 | Robustness | walk-forward train/validate/test; prefer plateaus over spikes | Chosen set |
| 7.4 | Session profiles | store `session_profiles` in `oco_config.json`; live picks by session | Live uses profiles |
| 7.5 | Demo shadow | 1 week on demo; compare live CSV vs tester same window | Divergence understood |
| 7.6 | Live | smallest lot, single cycle, manual supervision | Stable |

---

## File map

| File | Action |
|---|---|
| `MQL5/Include/Oco/OcoTypes.mqh` | new |
| `MQL5/Include/Oco/OcoConfig.mqh` | new |
| `MQL5/Include/Oco/OcoStrategy.mqh` | new |
| `MQL5/Include/Oco/BridgeServer.mqh` | new (refactored from `experts/MT5Bridge.mq5`) |
| `MQL5/Experts/OCO_Strategy.mq5` | new entry point |
| `experts/MT5Bridge.mq5` | keep as reference / later retire or make a thin wrapper |
| `services/oco-control/` | new control/telemetry service |
| `services/backtest-runner/` | new tester orchestrator |
| `services/strategy-oco/` | delete |
| `docker-compose.yml` | remove OCO strategy block; add control service |
| `dashboard/app.py` | route OCO backtests to runner; OCO control proxy |
| `dashboard/frontend/.../Backtest.tsx` | expanded params |
| `dashboard/frontend/.../OcoLive.tsx` | new live page |
| `tester.ini`, `scripts/run_tester.*` | new |

---

## Risks / notes

- Tester ≠ live fills; real ticks and spread help but slippage/requotes remain.
- Tick history depth is the main data risk; verify before tuning.
- `OnTimer` is unreliable for strategy logic in the tester — only `OnTick`/`OnTradeTransaction`.
- Server time ≠ UTC; session logic must convert explicitly.
- Hedging vs netting must match between tester and live.
- Run the tester off the live VPS (1 vCPU).
- Keep one implementation: no strategy math in Python.
