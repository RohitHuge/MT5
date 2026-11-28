# STRATEGY — problems, fixes, and the tester workflow

**Strategy:** OCO dual-stop breakout + trailing SL · **Instrument:** XAUUSD · **Timeframe:** M1
**Code:** `experts/oco/OcoStrategy.mqh` (logic) · `experts/OCO_Tester.mq5` (tester entry) · `experts/OCO_Strategy.mq5` (live entry)
**Last verified:** 2026-11-24

---

## 0. What the strategy actually does

Per cycle, at the close of an M1 bar:

1. `ref` = previous bar close (default `reference_method = last_close`)
2. Place **BUY STOP** at `ref + distance + spread` and **SELL STOP** at `ref − distance`
3. Each leg carries an initial SL of `initial_sl_pips`
4. Whichever triggers first becomes the position; the sibling is cancelled in `OnTradeTransaction` (same tick)
5. Once profit ≥ `trail_activation_pips`, the SL follows the peak at `trail_distance_pips`, ratcheting only in the profitable direction, minimum step `trail_step_pips`
6. Exit by trailed SL, hard TP, partial close, or `max_holding_bars` timeout
7. Cooldown `cooldown_bars`, then the next cycle

**One cycle at a time.** `m_legs[2]` and `m_trade` are single-slot, so a new OCO cannot be placed while one is `PENDING` or `ACTIVE`.

---

## 1. P0 — The risk geometry was inverted (root cause of losses)

### Problem
Default parameters were `initial_sl_pips=80`, `trail_distance_pips=30` (and 5 in earlier sweeps). That means:

```
avg_win  ≈ trail_distance × $0.10/point   →  ~$1.00
avg_loss ≈ initial_sl     × $0.10/point   →  ~$8.00
```

Measured on real ticks (VPS, 2026-11-17, `sl=80 act=10 trail=5`):

```
62 trades · win 83.9% · avg_win +0.97 · avg_loss -8.19 · PF 0.62 · net -31.26
break-even win rate needed: 89.4%   achieved: 83.9%
```

And your local run (2026-11-17, `sl=80 act=20 trail=30`), de-duplicated:

```
35 trades · win 40.0% · avg_win +3.31 · avg_loss -5.83 · net -95.67
never trailed and lost full SL: 42 of 60 losses
```

**An 83.9% win rate that still loses money is proof the geometry is wrong, not the signals.** The trail caps every winner at roughly the trail distance, while the stop gives away 8× that.

### Fix
`trail_distance_pips > initial_sl_pips`. Tested in MQL5 real ticks:

```
D  sl=30 act=25 trail=80   3/4 days positive   PF 1.32   net +59.20
   avg_win +8.61  avg_loss -2.91  win 28.5%   (needs only ~25%)
```

Low win rate, positive expectancy — that is the correct shape for a breakout system.

### Status
**Directionally proven, not yet validated.** 4 days is not a sample.

---

## 2. P0 — Parameters are not finalised

### Problem
Best candidate has 4 days of evidence. Earlier "winners" collapsed completely:

| Config | Optimised on | Validated on | Outcome |
|---|---|---|---|
| `sl80 act10 trail5` | Nov 19 only | Nov 16,17,18,20 | PF 1.47 → 0.27 / 0.62 / 0.60 / 0.79 ❌ |
| `sl30 act25 trail80` | — | 4 days | PF 1.32, 3/4 positive ⚠️ |

The first row is textbook overfitting: 75 combos on one day always yields a winner.

### Fix
1. Extend `sl=30 act=25 trail=80` to **20–30 days**, require ≥60% of days positive.
2. Sweep its neighbourhood to confirm a **plateau**, not a spike:
   `sl 30/35/40` × `trail 70/80/90/100` × `act 20/25/30` = 36 combos.
3. Add `min_atr_pips = 8–10` to skip ranging hours (likely the source of the one losing day).
4. Try two-stage trail: lock breakeven at +15 pips, then loosen to 50–80 once profit exceeds 25.

### Acceptance
A parameter set that is positive on ≥60% of 20 days, with worst-day loss < 2% of deposit, on **real ticks**.

---

## 3. P1 — Only MQL5 real ticks can be trusted (harness was wrong)

### Problem
An independent Python replay was written to verify the EA. It reported **+24.48** where MQL5 reported **−31.26** on identical bars. Two defects, both in the harness:

1. **Look-ahead bias** — the trail was raised using the bar's `high`, then the same bar's `low` was tested against the *new* SL. If the low came first, that exit was impossible.
2. Even after fixing that, bar data cannot resolve whether high or low came first.

```
optimistic  (biased):  62 trades  net +40.90  PF 1.85
conservative(correct): 60 trades  net +24.48  PF 1.44
MQL5 real ticks:       62 trades  net -31.26  PF 0.62
```

Every parameter conclusion drawn from Python was therefore unreliable and has been retracted.

### Fix
- **Rule:** only numbers from the MQL5 Strategy Tester with `Model=4` (every tick based on real ticks) are authoritative.
- Keep the Python replay only as a fast coarse filter, clearly labelled.
- Always re-verify shortlisted parameters in MQL5 before acting.

### Acceptance
No parameter decision is made without a `Model=4` confirmation.

---

## 4. P1 — Local and server runs are not comparable

### Problem
Your local run differed from the server in three ways that invalidate comparison:

| Setting | Local (Nov 24) | VPS runner |
|---|---|---|
| `Model` | **0** (every tick, *generated* from M1) | **4** (real ticks) |
| `Deposit` | **10000** | 1000 |
| `initial_sl / trail` | 80 / 30 (old) | — |

`Model=0` synthesises intrabar movement, which is exactly what trailing stops are most sensitive to. Results do not transfer.

### Fix
Pin these in every comparison run: `Model=4`, `Deposit=1000`, `Leverage=1:100`, and record them with the result.

### Acceptance
A local run and a server run of the same params/day produce metrics within a few percent.

---

## 5. P1 — The trade CSV accumulates across runs

### Problem
`oco_trades.csv` is opened `FILE_READ|FILE_WRITE` and appended, so consecutive test runs mix together. Your last local file had **124 rows for 76 unique trades** — 48 duplicate `(opened_at, direction)` keys, one ticket repeated 4×. Naive analysis reported −138.17 when the real figure was −47.18 / −95.67 across two days.

### Fix
- Delete `Common\Files\oco_trades.csv` before every run (the VPS `run_tester.sh` already does this).
- Add a `run_id` column so rows are attributable to a run.

### Acceptance
Row count after a run equals the trade count reported by the tester.

---

## 6. P2 — Trailing-exit reason is always `SL`

### Problem
Every closed trade records `reason = SL`, including winners, because the trail *is* the exit and the broker fills it as a stop. You cannot distinguish "stopped out at a loss" from "trailed out in profit" without comparing `final_sl` vs `initial_sl`.

### Fix
Add a `trail_active` boolean (or `exit_kind` = `INITIAL_SL` / `TRAILED_SL` / `TP` / `TIMEOUT`) to `OcoClosedRecord` and the CSV.

### Acceptance
CSV shows exit kinds split meaningfully across a run.

---

## 7. P2 — Config changes mid-cycle alter the live trail

### Problem
`ApplyConfigJson()` (line 373) is applied immediately, and `ManageTrade()` reads `m_cfg` every tick. Changing `trail_distance_pips` while a position is open therefore **modifies the running trade's behaviour**, not just future cycles.

Rules that already exist:
- Changing while `PENDING`/`ACTIVE` is **rejected** unless `force=true` (line 412)
- Changing `magic` mid-cycle is **always rejected** (line 418)
- `atr_period` / `ema_fast` / `ema_slow` changes recreate indicator handles automatically (line 431)
- Everything is persisted to `oco_config.ini` (line 435)

### Fix
Decide policy. Recommended: freeze a copy of config at cycle start so a cycle always runs on the parameters it was armed with.

### Acceptance
A mid-trade config change affects the next cycle only.

---

## 8. Missing features worth having

| Feature | Why | Effort |
|---|---|---|
| **Daily loss circuit-breaker** | stop trading after N% drawdown in a day | small |
| **Dry-run / paper mode** | live ticks, zero orders, chart objects | ~150 lines |
| **Multi-cycle mode** | allow 2–3 concurrent OCO pairs (needs indexed state) | ~150 lines |
| **Build stamp** | `#define OCO_BUILD` printed in `OnInit` + CSV header | 3 lines |
| **Session profiles** | different params per session | medium |

---

## 9. Tester workflow — how it works and what to build

### What MT5 gives us
The terminal writes its own reusable config. Verified file:

```
C:\Users\Rohit Huge\AppData\Roaming\MetaQuotes\Terminal\D0E8...\MQL5\Profiles\Tester\
    OCO_Strategy.XAUUSD.M1.20261117_20261118.000.ini      (UTF-16LE)
```

```ini
[Tester]
Expert=OCO_Strategy.ex5
Symbol=XAUUSD
Period=M1
Model=0
FromDate=2026.11.17
ToDate=2026.11.18
Deposit=10000
Leverage=100
Visual=1

[TesterInputs]
InpDistancePips=10.0||30.0||3.000000||300.000000||N
InpInitialSlPips=80.0||80.0||8.000000||800.000000||N
...
```

`Visual=1` gives the chart. `Visual=0` runs headless. `terminal64.exe /config:<ini>` runs it unattended.

### Hard-won quirks

| Quirk | Symptom | Fix |
|---|---|---|
| `FromDate == ToDate` | `tester didn't start` | always use a **2-day minimum** range |
| `#import "ws2_32.dll"` in the EA | `DLL loading is not allowed` at global init | use **`OCO_Tester.mq5`** (no DLL, no server) |
| `ExpertParameters=` in the ini | tester hangs | place the `.set` in `MQL5\Profiles\Tester`, or use `[TesterInputs]` |
| A failed run wedges the next | repeated `didn't start` | `wineserver -k` + `pkill -9 metatester64` |
| Terminal is single-instance | `/config:` attaches to the open window instead of testing | close MT5 first, reopen after |
| `Optimization=1/2` headless | unsupported in this build | run sequentially |
| CSV appends | duplicate trades | delete before each run |
| `Model=0` vs `4` | different results | pinned to 4 for decisions |

### The planned script

```
scripts/oco/local/
  mt5_ini.py        read/write the UTF-16LE tester ini safely
  run_compare.py    N cases × M days → MT5 headless → metrics table
  analyze.py        metrics + report.md
  stamp.py          hash .mq5/.mqh, compare against git HEAD
```

**Usage**
```
run_compare.py --cases baseline,corrected --dates 2026.11.17,2026.11.18 \
               [--visual] [--model 4] [--deposit 1000] [--expert OCO_Tester]
```

**Per case, in order**
1. Back up the real tester ini.
2. Copy it, replace **only** `[TesterInputs]` → `oco_cmp_<case>.ini` (UTF-16LE preserved).
3. Force `Model=4`, `Deposit=1000`, `Leverage=1:100` so results match the VPS.
4. Delete `Common\Files\oco_trades.csv`.
5. Close MT5 if running (single-instance trap).
6. Launch `terminal64.exe /config:<ini>`.
7. Wait for exit; detect `tester didn't start` / DLL error / zero trades and fail loudly.
8. Parse the CSV → metrics.
9. Save `runs/<ts>-<case>/{params.json,trades.csv,metrics.json,hashes.json}`.
10. Print a side-by-side table and write `report.md`.
11. Reopen MT5 if it was open.

`--visual` sets `Visual=1` (you watch the chart, ~3 min/day). Default headless (~20 s/day).

### Visual vs headless

| Flag | `Visual` | Speed | Chart |
|---|---|---|---|
| `--visual` | 1 | ~3 min/day | yes |
| default | 0 | ~20 s/day | no |

Recommended: run the grid headless, then re-run the winner with `--visual` once to watch it behave.

### Code-identity guarantee
Verified 2026-11-24 — all four strategy headers are byte-identical local ↔ VPS:

```
OcoStrategy.mqh   F9221F52EBE41B8F  =  f9221f52ebe41b8f
OcoConfig.mqh     79348C03CC73DD51  =  79348c03cc73dd51
OcoTypes.mqh      0ACA86AACF9742B7  =  0aca86aacf9742b7
BridgeServer.mqh  41F6F1164D519F2D  =  41f6f1164d519f2d
```

`.ex5` differs by design (embedded build path/timestamp), so **compare sources, not binaries**. Adding a `#define OCO_BUILD` printed in `OnInit` and the CSV header makes this automatic.

---

## 10. Ordered plan

| # | Task | Blocks demo? |
|---|---|---|
| 1 | Fix risk geometry (`trail > sl`) | **yes** |
| 2 | Build `run_compare.py` + `mt5_ini.py` | **yes** |
| 3 | Validate `sl30/act25/trail80` over 20–30 days | **yes** |
| 4 | Neighbourhood sweep → confirm plateau | **yes** |
| 5 | Add build stamp + `exit_kind` column | no |
| 6 | Daily loss circuit-breaker | recommended |
| 7 | Dry-run mode | optional |
| 8 | Multi-cycle mode | only if activity is too low |

**Target definition of done:** positive expectancy on ≥60% of 20 days, worst-day loss < 2% of deposit, real ticks, and reproducible from source hashes.
