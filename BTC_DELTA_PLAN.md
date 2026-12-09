# BTC OCO Bot — Delta Exchange Build Plan

**Instrument:** BTCUSD Perpetual (linear, USD-settled)  
**Strategy:** OCO dual-stop breakout on 5-minute candle closes  
**Account:** Small capital — Rs 1,500–2,000 starting (~$17–24)  
**Target:** Rs 100–200 / day  
**Stack:** Python trader · FastAPI api · React ui · SQLite · Docker Compose

---

## Backtest Foundation (60 days, real Delta prod API data)

These numbers are the reason every parameter below is what it is.

| Variant | Win Rate | Net (30d) | Notes |
|---|---|---|---|
| Baseline (10-bar cooldown) | 73.2% | $182 | No filters |
| NY session only (13:00–21:00 UTC) | 76.5% | +18% | Best single filter |
| Weekday only (Mon–Fri) | 77.8% | Eliminates 5 losing days | All losses were Sat/Sun |
| **Dynamic cooldown** (win=5/loss=15/streak3=30) | **78.4%** | **Best risk-adjusted** | ← recommended |
| NY + weekday + dynamic cooldown | 79.1% | — | Full combo |

**Dollar-per-pip for BTCUSD linear perp:**
`1 pip ($0.50) × 0.001 BTC/contract × N contracts`
→ At 10 contracts: $0.005/pip · 100-pip winner = $0.50 (Rs 43)

---

## Repository Layout (current state — post-cleanup)

```
E:\PROJECTS\MT5-delta\
  trader/           engine.py  config.py  db.py  delta_ws.py  delta_client.py  main.py
  api/              main.py  db.py  models.py
  ui/               src/  Dockerfile  nginx.conf
  experiments/delta/          Delta client library (dependency of scripts)
  scripts/delta_*.py          25 diagnostic + paper-trading scripts
  analysis/                   backtest_delta_oco.py  btc_oco_analysis.py
  docker-compose.delta.yml
  .env.example.delta
```

**What is already built:** full 3-service app (trader + api + ui), state machine,
software SL, trailing ratchet, DRY_RUN mode, SQLite schema, WebSocket dashboard.

**What is not yet correct:** instrument constants are XAUTUSD-calibrated.
Everything below fixes that.

---

## Phase Map

```
Phase 1  ──► Phase 2  ──► Phase 3  ──► Phase 4  ──► Phase 5  ──► Phase 6
 Config      DB Schema    Engine       Engine        DRY_RUN      Live +
 Constants   Migration    Bar + PnL    Risk          Validation   Scale
```

Phases 1–3 are code changes only (no running system required).  
Phase 4 starts after 1–3 are done.  
Phase 5 is testnet with real orders.  
Phase 6 is production.

---

## Phase 1 — Instrument Constants & Config Defaults

**Files:** `trader/config.py`, `docker-compose.delta.yml`, `.env.example.delta`  
**Goal:** Replace all XAUTUSD-calibrated constants with BTCUSD values.

### P1-T1 — Fix instrument constants in `trader/config.py`

Change the three module-level constants:

| Constant | Old value | New value | Reason |
|---|---|---|---|
| `PIP` | `0.10` | `0.50` | BTCUSD min tick = $0.50 |
| `CONTRACT_OZ` | `0.001` | remove | Misleading name for BTC |
| `BASE_QTY` | _(add)_ | `0.001` | 1 BTCUSD contract = 0.001 BTC |
| `FEE_RATE` | _(add)_ | `0.0005` | Delta taker fee = 0.05% of notional |
| `FEE_PER_CONTRACT_SIDE` | `0.00038706` | remove | Was flat XAUTUSD fee — wrong for BTC |

**Add two new TradingConfig fields** (read from DB, hot-reloadable):

| Field | Default | Reason |
|---|---|---|
| `bar_resolution_secs` | `300` | 5-minute bars (backtest basis) |
| `cooldown_bars` | `10` | 10-bar cooldown between trades (50 min) |

**Update TradingConfig defaults** to BTC-validated values:

| Field | Old default | New default | Reason |
|---|---|---|---|
| `contracts` | `50` | `1` | Start tiny — scale after validation |
| `initial_sl_pips` | `10` | `20` | BTC needs wider SL (20 × $0.50 = $10) |
| `trail_activation_pips` | `2` | `12` | Activate trail at 12 pips profit |
| `trail_distance_pips` | `2` | `8` | Trail 8 pips behind peak |
| `trail_step_pips` | `2` | `4` | Ratchet in 4-pip steps |
| `midpoint_bars` | `20` | `20` | Keep — 20 × 5m = 100 min Donchian |
| `max_holding_bars` | `240` | `48` | 240 × 1m was 4h; 48 × 5m = 4h |
| `pending_expiry_bars` | `2` | `2` | 2 × 5m = 10 min OCO expiry |
| `max_daily_loss_usd` | `3.0` | `2.0` | Small account protection |

**Update default symbol:**
```python
symbol = (os.getenv("DELTA_SYMBOL") or "BTCUSD").strip().upper()
```

### P1-T2 — Update `docker-compose.delta.yml`

Change the trader environment default:
```yaml
- DELTA_SYMBOL=${DELTA_SYMBOL:-BTCUSD}    # was XAUTUSD
```

### P1-T3 — Update `.env.example.delta`

```
DELTA_ENV=testnet
DELTA_API_KEY=your_key_here
DELTA_API_SECRET=your_secret_here
DELTA_SYMBOL=BTCUSD
DRY_RUN=true
LOG_LEVEL=INFO
```

### P1-T4 — Verify config loads cleanly

```bash
cd E:/PROJECTS/MT5-delta
python -c "
import sys; sys.path.insert(0,'trader')
from config import load_env_config, TradingConfig, PIP, BASE_QTY, FEE_RATE
print('PIP:', PIP)
print('BASE_QTY:', BASE_QTY)
print('FEE_RATE:', FEE_RATE)
cfg = TradingConfig()
print('bar_resolution_secs:', cfg.bar_resolution_secs)
print('cooldown_bars:', cfg.cooldown_bars)
print('initial_sl_pips:', cfg.initial_sl_pips)
"
```

Expected: `PIP: 0.5 | BASE_QTY: 0.001 | FEE_RATE: 0.0005 | bar_resolution_secs: 300 | cooldown_bars: 10`

---

## Phase 2 — DB Schema Migration

**File:** `trader/db.py`  
**Goal:** Add `bar_resolution_secs` and `cooldown_bars` columns to the config table,
and update the seed row defaults to BTC values.

### P2-T1 — Add columns to `config` table DDL

In the `SCHEMA` string inside `db.py`, add two columns to the `config` table:

```sql
bar_resolution_secs    INTEGER NOT NULL DEFAULT 300,
cooldown_bars          INTEGER NOT NULL DEFAULT 10,
```

Place them after `max_daily_loss_usd` and before `updated_at`.

### P2-T2 — Add `ALTER TABLE` migration block

Existing deployed databases won't have these columns.
Add a migration guard inside `init_db()` after `conn.executescript(SCHEMA)`:

```python
for col, definition in [
    ("bar_resolution_secs", "INTEGER NOT NULL DEFAULT 300"),
    ("cooldown_bars",        "INTEGER NOT NULL DEFAULT 10"),
]:
    try:
        conn.execute(f"ALTER TABLE config ADD COLUMN {col} {definition}")
        conn.commit()
    except Exception:
        pass   # column already exists
```

### P2-T3 — Update seed config row defaults

In the `INSERT OR IGNORE INTO config` seed block, update:

```sql
INSERT OR IGNORE INTO config (
    id, contracts, distance_pips, initial_sl_pips,
    trail_activation_pips, trail_distance_pips, trail_step_pips,
    midpoint_bars, max_holding_bars, pending_expiry_bars,
    max_daily_loss_usd, bar_resolution_secs, cooldown_bars, updated_at
) VALUES (
    1, 1, 10.0, 20.0,
    12.0, 8.0, 4.0,
    20, 48, 2,
    2.0, 300, 10, datetime('now')
);
```

### P2-T4 — Update `get_config_row` to include new columns

Confirm the `SELECT *` or named-column select in `get_config_row()` will return
the two new columns. If it uses `SELECT *`, no change needed. If it names columns,
add `bar_resolution_secs` and `cooldown_bars`.

### P2-T5 — Verify schema

```bash
python -c "
import sys; sys.path.insert(0,'trader')
import sqlite3; from db import connect, init_db
conn = connect('/tmp/test_btc.db')
init_db(conn)
row = conn.execute('SELECT * FROM config').fetchone()
print(dict(row))
"
```

Expected: row contains `bar_resolution_secs=300` and `cooldown_bars=10`.

---

## Phase 3 — Engine: Bar Resolution + P&L Formula

**File:** `trader/engine.py`  
**Goal:** Fix the two hard bugs — 1-minute bars and wrong P&L math.

### P3-T1 — Fix bar boundary to use `bar_resolution_secs`

**Current (line ~114):**
```python
minute = ts // 60
```

**Replace with:**
```python
minute = ts // cfg.bar_resolution_secs
```

The variable name `minute` can stay — it's now "bar number" not "minute number".
Both `bar_minute` comparisons (`self.bar_minute == 0`, `minute != self.bar_minute`) work unchanged.

> **Why this matters:** At 5m resolution, the engine arms OCO once per 5 minutes
> instead of every 60 seconds. The backtest ran at 5m. Using 1m in live creates
> 5× more trades than the backtest, destroying the win rate.

### P3-T2 — Pass `bar_resolution_secs` from TradingConfig into bar logic

`cfg.bar_resolution_secs` must be accessible where `ts // cfg.bar_resolution_secs`
is evaluated. `cfg` is already in scope in the `run()` loop — no structural changes needed.

### P3-T3 — Fix gross P&L formula in `_close_trade()`

**Current (line ~397):**
```python
gross_pnl = (exit_price - tr.entry) * sign * tr.contracts * CONTRACT_OZ
fee       = FEE_PER_CONTRACT_SIDE * tr.contracts * 2
```

**Replace with:**
```python
pips      = (exit_price - tr.entry) * sign / PIP
gross_pnl = pips * PIP * BASE_QTY * tr.contracts
notional  = tr.entry * BASE_QTY * tr.contracts
fee       = notional * FEE_RATE * 2
```

**Verification example:**
- Entry: $95,000 | Exit: $95,100 | Direction: BUY | Contracts: 1
- pips = (95100 - 95000) × 1 / 0.50 = 200 pips
- gross = 200 × 0.50 × 0.001 × 1 = **$0.10**
- notional = 95000 × 0.001 × 1 = $95
- fee = $95 × 0.0005 × 2 = **$0.095**
- net = $0.10 − $0.095 = **$0.005** (Rs 0.43)

> At 1 contract, profits are tiny. This is correct — start at 1 contract to validate
> the logic, then scale. At 50 contracts: net = $0.25 (Rs 21) per 200-pip move.

### P3-T4 — Fix unrealised P&L formula in `_unrealised()`

**Current:**
```python
return (price - tr.entry) * sign * tr.contracts * CONTRACT_OZ
```

**Replace with:**
```python
pips = (price - tr.entry) * sign / PIP
return pips * PIP * BASE_QTY * tr.contracts
```

### P3-T5 — Update imports at top of `engine.py`

```python
from config import (
    BASE_QTY, FEE_RATE, INR_RATE, PIP,
    TradingConfig, load_trading_config,
)
```

Remove `CONTRACT_OZ` and `FEE_PER_CONTRACT_SIDE` from the import.

---

## Phase 4 — Engine: Risk Controls

**File:** `trader/engine.py`  
**Goal:** Add cooldown counter, weekday filter, and dynamic cooldown support.

### P4-T1 — Add `bars_since_close` counter to `OcoEngine.__init__()`

```python
self.bars_since_close = 0   # bars elapsed since last trade closed
```

### P4-T2 — Increment counter on every bar close

In `_on_bar_close()`, at the top of the method, before any other logic:

```python
if self.state in ("WAITING", "STOPPED"):
    self.bars_since_close += 1
```

### P4-T3 — Guard `_arm_oco()` with cooldown check

At the top of `_arm_oco()`, before the bar-history length check:

```python
if self.bars_since_close < cfg.cooldown_bars:
    log.debug("cooldown %d/%d bars", self.bars_since_close, cfg.cooldown_bars)
    return
```

### P4-T4 — Reset counter on trade close

At the end of `_close_trade()`, before `self.state = "WAITING"`:

```python
self.bars_since_close = 0
```

### P4-T5 — Add weekday filter to `_arm_oco()`

After the cooldown check, add:

```python
from datetime import datetime, timezone
weekday = datetime.now(timezone.utc).weekday()   # 0=Mon … 6=Sun
if weekday >= 5:   # Saturday=5, Sunday=6
    log.debug("weekday filter: skipping arm on %s", ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"][weekday])
    return
```

> **Why:** Backtest found 56% WR on Saturdays, 66% on Sundays vs 75-80% on weekdays.
> All 5 losing days in the 60-day period were Sat/Sun.

### P4-T6 — Add `cooldown_bars` field to `TradingConfig.distance` property block

Confirm `TradingConfig.bar_resolution_secs` and `TradingConfig.cooldown_bars` have
no computed property (they are raw ints — no conversion needed). No change required,
just verify they are present after Phase 1.

### P4-T7 — (Optional) NY session filter

If the weekday filter alone isn't enough, add after the weekday check:

```python
hour_utc = datetime.now(timezone.utc).hour
if not (13 <= hour_utc < 21):   # NY session 13:00–21:00 UTC (6:30–2:30 AM IST)
    log.debug("session filter: outside NY window (UTC %02d:xx)", hour_utc)
    return
```

> This is optional. NY filter alone gave 76.5% WR. Weekday+NY combo gave 79.1%.
> Start with weekday-only (simpler), add session filter after validation.

---

## Phase 5 — DRY_RUN Validation

**Goal:** Run the complete fixed bot locally against testnet with no real orders.
Confirm every change from Phases 1–4 behaves correctly before touching real money.

### P5-T1 — Set up environment

Create a local `.env` file (gitignored — never commit):
```
DELTA_ENV=testnet
DELTA_API_KEY=<your testnet key>
DELTA_API_SECRET=<your testnet secret>
DELTA_SYMBOL=BTCUSD
DRY_RUN=true
DB_PATH=./test_btc.db
LOG_LEVEL=DEBUG
```

### P5-T2 — Run trader in DRY_RUN mode

```bash
cd E:/PROJECTS/MT5-delta/trader
pip install -r requirements.txt
python main.py
```

### P5-T3 — Verify 5-minute bar closes

Watch logs. Expected output every 5 minutes:
```
bar close  state=WAITING  bars=N
ARM #1  ref=95123.50  BUY>95133.50  SELL<95113.50
```

If you see `ARM` every 60 seconds → bar resolution fix (P3-T1) was not applied.

### P5-T4 — Verify cooldown is enforced

After a [DRY] trade closes, check logs show:
```
cooldown 1/10 bars
cooldown 2/10 bars
...
cooldown 9/10 bars
ARM #2  ref=...
```

If the bot arms immediately after close → cooldown (P4-T3) was not applied.

### P5-T5 — Verify P&L calculation

After a [DRY] trade closes, check the log line:
```
CLOSED BUY entry=95000.00 exit=95050.00 gross=$0.05 fee=$0.09 net=$-0.04
```

Manual check: 100-pip move × $0.0005/pip/contract = $0.05 gross.
Fee = $95 notional × 0.0005 × 2 = $0.095. Net = -$0.045.
(A 100-pip move barely covers fees at 1 contract — this is correct and expected.)

### P5-T6 — Verify weekday filter

If running on Saturday or Sunday, confirm logs show:
```
weekday filter: skipping arm on Saturday
```

### P5-T7 — Verify DB state via API

Start the api service pointing to the same DB:
```bash
cd E:/PROJECTS/MT5-delta/api
DB_PATH=../trader/test_btc.db uvicorn main:app --port 8000
```

Check `GET /api/state` returns live state with correct BTC prices.
Check `GET /api/trades` shows trades with correct P&L after DRY_RUN closes.

### P5-T8 — Run for 1 full trading day (weekday)

Leave DRY_RUN running for a full day. At end of day verify:
- Bar count is `~288` (1440 min / 5 = 288 bars)
- Trade count is roughly `10–30` (backtest avg ~27/day)
- All net_pnl values are tiny negatives at 1 contract (fees dominate) — this is expected
- No crashes, no orphaned state

---

## Phase 6 — Live Testnet (Real Orders, Small Size)

**Goal:** Run with real API calls on testnet. Verify order placement, fill reconciliation,
and SL execution work correctly.

### P6-T1 — Confirm testnet BTCUSD product ID

```bash
python scripts/delta_spec_check.py
```

Note the `product_id` for `BTCUSD` on testnet — needed for `main.py`.

### P6-T2 — Set DRY_RUN=false on testnet

```
DELTA_ENV=testnet
DRY_RUN=false
```

Start with `contracts=1`. Monitor logs for:
```
LIVE fill entry=95023.50 sl=94983.50 (slippage 0.00 pips)
```

### P6-T3 — Verify SL execution

Watch a trade hit its SL. Confirm:
- `place_order(reduce_only=True)` fires correctly
- Exit price is logged
- DB trade row has `closed_at` and correct `net_pnl`
- Position is flat on Delta (verify via dashboard or `delta_state_check.py`)

### P6-T4 — Verify flatten command

Send `POST /api/control {"action":"flatten"}`.
Confirm position closes and state transitions to WAITING.

### P6-T5 — Run 48 hours on testnet

Minimum 20 trades before proceeding to production.
If WR < 55% over 20 trades on testnet: stop, diagnose before going live.

---

## Phase 7 — Production Go-Live

**Goal:** Real money, controlled size, monitored closely.

### P7-T1 — Get production BTCUSD product ID

```bash
DELTA_ENV=prod python scripts/delta_spec_check.py
```

### P7-T2 — Start at 1 contract, prod, DRY_RUN=false

```
DELTA_ENV=prod
DRY_RUN=false
contracts=1
```

Expected P&L at 1 contract: negligible (fees eat most profits).
**Purpose:** confirm live execution, not make money yet.

### P7-T3 — Monitor first 3 days

Check after every 10 trades:
- Win rate ≥ 60% (backtest was 78%; live slippage and spread will reduce this)
- No orphaned open positions
- DB matches exchange position exactly

### P7-T4 — Scale to 10 contracts after validation

After 30+ trades with WR ≥ 60%:
- Change `contracts=10` via `PATCH /api/config`
- Expected: Rs 5–15 per winning trade (10 contracts × ~100 pips × Rs 0.043/pip)

### P7-T5 — Scale to 50 contracts (target run rate)

After 100+ trades with WR ≥ 60% at 10 contracts:
- Change `contracts=50`
- Expected: Rs 25–75 per winning trade
- Target daily: Rs 100–200 on ~27 trades/day

### P7-T6 — Scaling rule

```
contracts=1    validation   (1–30 trades)
contracts=10   calibration  (31–130 trades, WR check)
contracts=50   target       (130+ trades, WR ≥ 60%)
contracts=100  aggressive   (only if WR ≥ 65% over 200 trades)
```

Never jump more than 5× at a time. Never scale during a drawdown streak.

---

## Security Constraints (non-negotiable, carry forward from all sessions)

1. **Never commit `.env`** — API keys go in Coolify env vars only
2. **`delta_live_testnet.py` hard-exits if `DELTA_ENV != testnet`** — do not weaken
3. **Keep `contracts` small** (1–10) while validating; scale only after WR confirmed
4. **Always leave the account flat** — if a run is interrupted, run `scripts/delta_flatten.py`
5. **`DRY_RUN=true` for every first run** in a new environment

---

## Execution Checklist (phases in order)

```
[ ] Phase 1 — config.py constants + TradingConfig defaults + compose + env
[ ] Phase 2 — db.py schema (new columns + migration + seed row)
[ ] Phase 3 — engine.py bar resolution + P&L formula
[ ] Phase 4 — engine.py cooldown counter + weekday filter
[ ] Phase 5 — DRY_RUN validation (1 full trading day, check all 8 tasks)
[ ] Phase 6 — Testnet live orders (48h, 20+ trades, WR ≥ 55%)
[ ] Phase 7 — Production (1 contract → 10 → 50, following scaling rule)
```

---

## Open Questions (decide before Phase 7)

1. **Session filter (P4-T7):** Weekday-only or weekday + NY session? NY adds ~3% WR
   but cuts trade count by ~60%. Start weekday-only, revisit after 100 live trades.

2. **Dynamic cooldown:** Backtest best variant was `win=5bars / loss=15bars / streak3=30bars`.
   This is not in Phase 4 above (only static 10-bar cooldown). Add in a Phase 4B
   if static cooldown underperforms after 50+ live trades.

3. **Contracts at start:** `contracts=1` means near-zero P&L after fees. This is intentional
   for validation. Accept it for the first 30 trades.

---

*Plan authored 2026-12-09. Based on 60-day backtest of real BTCUSD 5m data from Delta prod API.*  
*No code changes made in this document — all changes are in Phases 1–4.*
