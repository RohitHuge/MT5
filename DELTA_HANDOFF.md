# Delta Exchange — Handoff

**Last updated:** 2026-12-03
**Branch:** `main` · **Repo:** `RohitHuge/MT5`
**Status:** Live testnet engine is **working and validated end-to-end** (entry, exchange-side stop,
trailing ratchet, close, flat reconciliation). Strategy **profitability is not yet established** —
one 15-minute sample is not evidence of edge.

> This document covers the **Delta Exchange** module only.
> For the MT5/MQL5 OCO stack see `OCO_HANDOFF.md`. The two are independent:
> nothing in `experiments/delta/` imports or affects `experts/`, `services/`, or the dashboard.

---

## 1. What we are building

A trading system for **`XAUTUSD`** (gold perpetual futures, 1 contract = 0.001 XAUT ≈ $3.65 notional)
on Delta Exchange India, first on **testnet**, eventually production.

The strategy is the same **OCO dual-stop breakout with trailing SL** used in the MT5 stack, for
XAUUSD M1. It is implemented **twice** and the two must stay in lockstep:

| Implementation | Purpose | File |
|---|---|---|
| MQL5 (canonical) | MT5 live + Strategy Tester | `experts/oco/OcoStrategy.mqh` |
| Python (mirror) | Delta backtest | `experiments/delta/oco.py` |
| Python (mirror) | Delta live execution | `scripts/delta_live_testnet.py` |

Cycle logic (identical in all three):

```
ref        = previous 1-minute bar close
buy_stop   = ref + distance
sell_stop  = ref - distance
first side touched wins; the sibling is cancelled
entry      = at the stop price (market order + exchange bracket stop)
initial SL = entry ± initial_sl
trailing   = once profit >= trail_activation, SL follows the peak at trail_distance,
             only in the trade's direction, only when improving by >= trail_step
exit       = trailed SL
cooldown   = 5 bars, then re-arm
pending    = pair expires after pending_expiry_bars (60)
```

### The one architectural constraint that shapes everything

> **Delta has no buy-stop / sell-stop entry order.**

Delta exposes `limit_order`, `market_order` and *exit-side* stops (`stop_loss_order`,
`take_profit_order`, `trail_amount`) — but **no stop-entry**. So the OCO breakout **cannot** be
expressed broker-side. The entry must be **tick-driven in our own process**: watch the price, and when
it crosses a level, send a market order.

This is why the live engine is a Python process that polls, not a set of resting exchange orders.
It also means **the process must be running** for the strategy to work — there is no exchange-side
safety net for the entry.

---

## 2. The plan

| Phase | Scope | State |
|---|---|---|
| D1 | Connection — REST + WS, public endpoints | **done** |
| D2 | Signed auth, account reads, order-path validation | **done** |
| D3 | OCO strategy on live data, paper (no orders) | **done** |
| D4 | Testnet demo orders with exchange brackets | **done** |
| D5 | Trailing SL live-validated on testnet | **done** |
| D6 | Longer sample, statistical validation | **next** |
| D7 | Production, hard caps + kill switch | **pending** |

---

## 3. How far we have come

All of the following was **verified against the live testnet API**, not assumed:

| Capability | Status |
|---|---|
| Auth + HMAC signing | ✅ |
| Account / balance reads | ✅ |
| Market entry | ✅ |
| Exchange-side stop (via bracket) | ✅ |
| **Moving a stop (trailing)** | ✅ |
| Close + reconcile flat | ✅ |
| Position / order queries | ✅ |
| Clock sync + signature retry | ✅ |
| Single-instance guard | ✅ |
| Guaranteed flatten on any exit path | ✅ |
| Fee-accurate P&L | ✅ |

### Balance history

| When | Balance | Note |
|---|---|---|
| Start | $100.00000 | testnet grant |
| After 3 probe round trips | $99.99625 | ~0.4¢ on spreads/fees |
| After duplicate-engine incident | $99.74959 | ~$0.16 lost while two engines fought |
| **After 15-min validated session** | **$100.09939** | **+$0.3498** |

---

## 4. Last results — the 15-minute validated session

Log: `runs/live_20261203_150446.log` · JSON: `runs/live_testnet_20261203_151950.json`

```
554 ticks · avg spread $0.026 · 2 cycles armed · 2 trades · 2/2 trailed
```

| # | Side | Entry | Exit | Ratchets | P&L |
|---|---|---|---|---|---|
| 1 | BUY | 3654.81 | 3658.23 | 4 | **+$0.1005** |
| 2 | BUY | 3659.79 | ~3667.1 | 8 | **+$0.2493** (flattened at shutdown) |

```
net realised   +$0.3498   (Rs +29.98)
balance        $99.74959 -> $100.09939
final state    position 0 · open orders 0
```

Trade 1's full trail ladder — this is the proof that the ratchet works:

```
filled 3654.81   stop 3652.81
TRAIL 3652.81 -> 3654.79   (peak 3656.29)
TRAIL 3654.79 -> 3656.09   (peak 3657.59)
TRAIL 3656.09 -> 3657.52   (peak 3659.02)
TRAIL 3657.52 -> 3658.75   (peak 3660.25)
CLOSED @ 3658.23
```

### What this result does NOT prove

- **2 trades is not a sample.** Both were BUY and both won because gold trended up through the
  session. That is one favourable window, not a win rate.
- Testnet fills come from a **synthetic book**. Observed slippage has ranged **−$0.54 to +$0.50**
  on a $0.02 spread. Production slippage is unknown.
- Long-run expectancy is unmeasured.

---

## 5. The cost model — read this before changing any parameter

Measured on testnet, confirmed to the cent against the balance:

```
taker fee        $0.00038706 per contract per side
round trip       $0.0294  at 38 contracts
P&L per $1 move  $0.038   at 38 contracts   (contracts × 0.001)
```

**Breakeven = $0.77 of gold movement per trade — and it is independent of size**, because both the
fee and the P&L scale linearly with contracts.

Any configuration whose **average win is under ~$0.80 of gold per trade is structurally
negative on Delta**, no matter how attractive the win rate looks. This is *not* modelled in the MT5
backtests. Before trusting any MT5 parameter set (e.g. config D with avg win ≈ $8.61), re-check it
against this $0.77 floor.

---

## 6. Important directories and files

```
E:\PROJECTS\MT5\
├── experiments/delta/          ← the Delta module (self-contained)
│   ├── .env                    ← credentials — GITIGNORED, never commit
│   ├── .env.example            ← template
│   ├── README.md               ← module overview, endpoints, CLI
│   ├── client.py               ← REST client, HMAC signing, clock sync  ← MODIFIED
│   ├── config.py               ← Settings / load_settings()
│   ├── ws.py                   ← websocket client
│   ├── data.py                 ← candle fetch, paging, CandleStore, clean_bars
│   ├── oco.py                  ← OCO backtest simulator (mirrors the MQL5 EA)
│   ├── sweep.py, sim.py        ← parameter sweeps / simulation
│   ├── audit.py, report.py     ← reporting
│   ├── funding.py              ← perp funding estimates
│   ├── cli.py                  ← `python -m delta.cli ...`
│   ├── orders_check.py         ← validates the order path, places nothing
│   ├── inspect.py, rawdump.py  ← ad-hoc inspection
│   ├── oco_debug.py, oco_diag.py
│   └── tests/                  ← pytest
│
├── scripts/                    ← operator scripts (flat, many delta_*.py)
│   ├── delta_live_testnet.py   ← ★ THE LIVE ENGINE
│   ├── delta_oco_paper.py      ← paper mode, places no orders
│   ├── delta_roundtrip.py      ← buy → bracket stop → close, 1 contract
│   ├── delta_stop_edit.py      ← proves a stop can be moved (trailing)
│   ├── delta_flatten.py        ← ★ EMERGENCY: close everything, cancel all orders
│   ├── delta_state_check.py    ← read-only: balance / position / orders
│   ├── delta_ip_probe.py       ← is the API key's IP whitelist happy?
│   ├── delta_clock_check.py    ← clock offset vs Delta
│   ├── delta_latency_check.py  ← RTT to testnet / prod / control
│   ├── delta_stability.py      ← 8-sample link health before a live run
│   ├── delta_auth_check.py     ← signing / credentials
│   ├── delta_key_probe.py      ← which environment recognises a key
│   ├── delta_spec_check.py     ← instrument spec (contract value, limits)
│   ├── delta_fills_probe.py    ← fill history, newest first
│   ├── delta_oco_{combos,hourly,oos,diag}.py  ← strategy analysis
│   ├── delta_ema_backtest.py, delta_threshold_probe.py
│   ├── delta_data_probe{,2,3}.py, delta_bar_quality.py, delta_source_probe.py
│   └── _ws_*.py                ← websocket experiments
│
└── runs/                       ← outputs
    ├── live_<timestamp>.log    ← full engine trace (self-written, line-buffered)
    └── live_testnet_<ts>.json  ← machine-readable summary of each session
```

### `experiments/delta/client.py` — the one file not in its original state

Two additions, both load-bearing:

1. **`sync_clock()`** — measures the offset between local time and Delta's server clock from a
   ticker timestamp (midpoint of the round trip) and stores it in `self.clock_offset`.
   Signing uses `int(time.time() + self.clock_offset)`.
2. **One retry on `expired_signature`** — if a signed request returns 401 with a signature error,
   the client resyncs the clock, re-signs, and retries once. Without this, a single slow request
   kills a live session.

---

## 7. Important commands

All commands are run from `E:\PROJECTS\MT5`.

### Before any live run (do these in order)

```powershell
python scripts\delta_ip_probe.py        # whitelist OK?  -> "balances OK - whitelist fine"
python scripts\delta_clock_check.py     # offset should be within a couple of seconds
python scripts\delta_stability.py       # expect "slow/failed: 0/8"
python scripts\delta_state_check.py     # MUST be position 0 / orders 0 before starting
```

### Run the live engine

```powershell
# dry run — proves config, sends nothing
python scripts\delta_live_testnet.py --dry-run

# the real thing
python scripts\delta_live_testnet.py --minutes 15
```

**Launch it detached**, not as a tracked background task — background shell tasks in this
environment receive a Ctrl-C and die with exit code `3221225786` (`STATUS_CONTROL_C_EXIT`):

```powershell
$p = Start-Process -FilePath "python" `
     -ArgumentList "-u","scripts\delta_live_testnet.py","--minutes","15" `
     -RedirectStandardOutput "runs\detached.out" `
     -RedirectStandardError  "runs\detached.err" `
     -WindowStyle Hidden -PassThru
"PID=$($p.Id)"
```

Then watch `runs\live_<timestamp>.log` (the engine writes it itself, line-buffered — the shell
redirect files can stay empty and are useless for monitoring).

### Engine flags

| Flag | Default | Meaning |
|---|---|---|
| `--minutes` | 15 | session length |
| `--dry-run` | off | print config, send nothing |
| `--distance-pips` | 10 | ref ± distance. 10 pips = **$1.00** |
| `--sl-pips` | 20 | initial SL. 20 pips = **$2.00** |
| `--act-pips` | 10 | trail activation. = **$1.00** |
| `--trail-pips` | 15 | trail distance. = **$1.50** |
| `--step-pips` | 5 | minimum ratchet. = **$0.50** |
| `--contracts` | 38 | 38 × 0.001 XAUT ≈ $138 notional |
| `--max-loss` | 1.00 | abort after this many USD realised loss |
| `--expiry-bars` | 60 | bars a pending pair stays live (EA parity) |
| `--cooldown-bars` | 5 | bars to wait after a close (EA parity) |

**Pip convention:** `PIP = 0.10` on this instrument (10 ticks of $0.01). One MT5 "pip" on XAUUSD.

### Analysis and paper trading

```powershell
python scripts\delta_oco_paper.py --minutes 60 --source ws      # no orders, no key
python -m delta.oco --from 2026-11-16 --to 2026-11-20 --lots 0.1 --distance 100 --pip-points 10
python -m delta.cli check
python -m pytest experiments/delta/tests -q
```

### Emergency

```powershell
python scripts\delta_flatten.py     # closes any position, cancels all orders, prints balance
```

Use this if a run is killed mid-trade. It is idempotent and safe to run repeatedly.

---

## 8. Delta API facts — hard-won, do not re-learn

These cost hours to discover. Verified against the live testnet.

1. **`stop_loss_order` is NOT a valid `order_type`.** Only `limit_order` / `market_order`:
   ```
   HTTP 400: Allowed values are limit_order, market_order
   ```
   Exchange stops exist **only inside a bracket**.

2. **Entries are `market_order` + `bracket_stop_loss_price`.** The exchange creates the resting
   sell/buy stop automatically, as a separate `pending` order with its own `id`.

3. **The bracket stop is computed from the pre-trade price**, so after the fill you must `PUT` the
   stop to `fill ± sl_distance`. Otherwise the real risk differs from the intended risk on every
   trade. Observed: intended 2.00 distance, actual 1.46.

4. **Moving a stop** — this is what trailing needs:
   ```
   PUT /v2/orders  {"id": <stop_id>, "product_id": <pid>, "size": <contracts>, "stop_price": "3658.75"}
   ```
   `id` + `product_id` + `size` + `stop_price`. Using `order_id` or
   `bracket_stop_loss_price` in the body does not work.

5. **`GET /v2/positions` returns a bare dict, not a list**, when there is one position
   (`{"size": 38, "entry_price": "3652.47"}`), and a **zero-size dict** when flat
   (`{"size": 0, "entry_price": null}`). Always normalise with an `as_list()` helper.

6. **`GET /v2/positions` requires `product_id` or `underlying_asset_symbol`** — with neither it is
   HTTP 400 `bad_schema`.

7. **Fills come back newest-first** and include the whole history. To find an exit, take the first
   fill whose `side` is opposite the entry side.

8. **Signing:** `hex(HMAC_SHA256(secret, method + timestamp + path + query + body))`, headers
   `api-key`, `timestamp`, `signature`. `timestamp` must be within a few seconds of server time —
   a slow link trips `expired_signature` even with a correct clock.

9. **The API key has an IP whitelist.** When your public IP rotates you get:
   ```
   HTTP 401 {'code': 'ip_not_whitelisted_for_api_key', 'context': {'client_ip': '106.192.114.22'}}
   ```
   Fix it in the Delta UI (add the IP, or drop the whitelist for testnet).

10. **Candle history is capped at 4000 bars per request** — page backwards and cache locally.

11. **No XAUUSD spot on Delta.** Gold = `XAUTUSD` perpetual futures.

### Instrument constants

| Field | Testnet | Prod |
|---|---|---|
| `product_id` | `181689` | `131253` (observed — re-fetch before relying on it) |
| `contract_value` | 0.001 XAUT | same |
| `tick_size` | 0.01 | same |
| `taker fee` | $0.00038706 / contract / side | verify — likely differs |

### Endpoints

| Purpose | URL |
|---|---|
| Testnet REST | `https://cdn-ind.testnet.deltaex.org` |
| Testnet WS | `wss://socket-ind.testnet.deltaex.org` |
| Production REST | `https://api.india.delta.exchange` |
| Production WS | `wss://socket.india.delta.exchange` |

---

## 9. Bugs found and fixed (do not reintroduce)

These were all found by running the thing, not by reading it.

1. **The breach check did not exist.** `on_tick()` handled only the `ACTIVE` state, so an armed pair
   (`PENDING`) was never monitored and could never trigger. The engine sat idle for 9 minutes with a
   valid pair. Fixed by adding `_check_breach()`, called on every tick while `PENDING`:
   ```python
   if ask >= self.buy_level:  self._enter(ts, "buy", ...)
   elif bid <= self.sell_level: self._enter(ts, "sell", ...)
   ```

2. **Two engines on one account.** The second engine's every entry failed with
   `HTTP 400 {'code': 'bracket_order_position_exists'}` while both trailed the same stop.
   Fixed with a **port-bind mutex** (`acquire_lock(45999)`) — the OS releases it on process death,
   so a stale lock cannot wedge future runs.

3. **The shutdown flatten was invisible.** An open trade closed in the `finally` block was never
   recorded, so the summary said "1 trade" while the balance moved by two. Fixed by calling
   `_reconcile_close(..., reason="SHUTDOWN")` after flattening.

4. **Fees were missing from P&L.** Gross P&L disagreed with the balance by exactly
   `0.00038706 × contracts × 2`. Fixed by subtracting entry+exit fees in `_reconcile_close()`.

5. **`finally` did not guarantee a flatten.** The first version put `engine._flatten()` *after* the
   tick loop, so any exception left the account exposed. Fixed with `try/except/finally`.

6. **Config divergence from the EA.** My engine defaulted to `pending_expiry_bars=1, cooldown_bars=0`
   while the MQL5 EA uses **60 and 5**. Now exposed as `--expiry-bars` / `--cooldown-bars` with the
   correct defaults.

7. **`bar_close` was the first tick of the new bar, not the close of the old one.** Fixed by tracking
   `last_mid` and using it when the minute rolls over.

8. **A dead feed spun for the whole session.** Now aborts after 60 consecutive fetch failures.

---

## 10. Operational gotchas

- **Never run two instances.** The lock protects against it, but do not delete the guard.
- **Background shell tasks get killed.** Use `Start-Process … -WindowStyle Hidden` (detached).
  Exit code `3221225786` = Ctrl-C; it is *not* a Python error.
- **The shell redirect files are unreliable** (`runs\detached.out` / `.err` may be empty). Always
  read `runs\live_<timestamp>.log`, which the engine writes itself with `buffering=1`.
- **Windows shell:** `head`, `grep`, `&&`, and single-quote quoting do not work in `cmd.exe`.
  Use PowerShell, or Python one-liners, or the dedicated file/grep tools.
- **Whitelist IPs rotate.** Run `delta_ip_probe.py` first; a rotated IP looks like an auth failure.
- **High RTT breaks signing.** If `delta_latency_check.py` shows >2 s, do not start a session — the
  signature window will expire. `delta_stability.py` is the go/no-go check.
- **Clock drift** is applied automatically; if you see `expired_signature` anyway, it is latency, not
  the clock.

---

## 11. What is next, in priority order

1. **Get a real sample.** One 15-minute session proves the plumbing, not the strategy. Run several
   hours (or a few sessions across different sessions of the day) and report win rate, average win,
   average loss, and profit factor **after fees**.
2. **Re-validate every MT5 parameter set against the $0.77 breakeven.** Any configuration with an
   average win below that is dead on arrival at Delta.
3. **Measure production slippage.** Testnet is synthetic. Until real fills are measured, all P&L is
   directional only.
4. **Consider maker entries** (limit orders at the stop level) to avoid the taker fee entirely —
   this alone changes the breakeven from $0.77 to ~$0.
5. **Add a kill switch and hard caps** (max position, max daily loss, max trades/hour) before any
   production consideration.
6. **Optional:** mirror the Delta OCO state into the dashboard alongside the MT5 OCO page.

---

## 12. Handoff checklist for the next agent

Start here:

```powershell
cd E:\PROJECTS\MT5
python scripts\delta_ip_probe.py       # if this fails, get the IP whitelisted first
python scripts\delta_state_check.py    # confirm flat: position 0, orders 0
```

Then read, in this order:

1. `scripts/delta_live_testnet.py` — the engine (state machine + exchange wiring)
2. `scripts/delta_roundtrip.py` — the smallest proof of the order path
3. `scripts/delta_stop_edit.py` — the smallest proof that a stop can be moved
4. `experiments/delta/client.py` — signing, clock sync, retry
5. `experiments/delta/oco.py` — the backtest mirror of the MQL5 EA
6. `TODO.md` §9 — the live task tracker for this module

### Rules

- **Testnet only.** `delta_live_testnet.py` hard-exits if `DELTA_ENV != testnet`. Do not weaken that.
- **Never commit `experiments/delta/.env`.**
- **Keep `contracts` small** while testing (38 ≈ $138 notional). Scale only after a validated sample.
- **Always leave the account flat.** If a run is interrupted, run `delta_flatten.py`.
- **Do not change the strategy logic without changing `experts/oco/OcoStrategy.mqh` too** — the
  Python engines are meant to mirror it exactly.
- **Report fees separately from gross P&L.** The fee is the difference between a winning system and
  a losing one here.

---

## 13. Uncommitted state at handoff

```
 M TODO.md
 M experiments/delta/client.py
?? scripts/delta_{auth_check,clock_check,fills_probe,flatten,ip_probe,key_probe,
                  latency_check,live_testnet,roundtrip,spec_check,stability,
                  state_check,stop_edit}.py
?? OCO_HANDOFF.md
?? analysis/oco-sweeps/…
```

Nothing has been committed for the Delta module yet. Balance at handoff: **$100.09939**, flat.
