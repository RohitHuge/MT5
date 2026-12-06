# Vantage Demo — Trade Log Analysis

Everything needed to reproduce, extend, or distrust the conclusions in this folder.
Archived 2026-12-04 from the MT5 VPS after the account moved to XM, then Skyriss.

---

## 1. Where the data is

### Local (this repo)

```
analysis/vantage/
  oco_trades.csv          2,838 trades, 314 KB   ← the only input the scripts need
  oco.db                  6.2 MB SQLite snapshot (state, config, trades, events)
  oco_config.ini          strategy params in force during the run
  oco_test.set            EA input file
  startup_test.ini        EA launch config
  MANIFEST.txt            account login, broker, server, symbol, archived_at
  MQL5-logs/*.log         EA journals (UTF-16LE) - entry/setup/trail decisions
  terminal-logs/*.log     terminal journals (UTF-16LE) - broker fills/cancels
  vantage-archive.tgz     the original tarball, unmodified
  analyse.py              main report (hourly, daily, loss profile, MFE)
  stability.py            per-day stability check (READ THIS BEFORE TRUSTING)
```

### Source on the MT5 VPS

```bash
ssh mt5 "ls -la /var/lib/oco-control/archive/26396767_vantage-20261203-145303/"
# re-download:  tar czf /tmp/v.tgz -C <dir> . && scp mt5:/tmp/v.tgz .
```

---

## 2. Account and units — read this before any maths

| | |
|---|---|
| login | `26396767` |
| broker | Vantage Markets (Pty) Ltd |
| server | `VantageMarkets-Demo` — **demo**, not real money |
| symbol | `XAUUSD` |
| period in tester | M1 |
| lots | 0.05 |
| contract size | 100 oz |

```
pip_points  = 10
_Point      = 0.01
Pip()       = 10 x 0.01 = $0.10 of gold price        <- one "pip"

1 pip  = $0.10 of price = $0.50 of money   (100 oz x 0.05 lots)
10 pip = $1.00 of price = $5.00 of money   <- initial_sl
```

**All timestamps in the CSV are BROKER time, which is UTC+2 on this account.**
To get UTC subtract 2 hours. Do not mix this up: the XM archive used the same
offset, but it is not guaranteed for other brokers.

### CSV schema

```
ticket,direction,entry,initial_sl,final_sl,peak,exit_price,reason,lots,profit,
opened_at,closed_at,bars_held
```

- `entry` — actual fill price (not the pending order price)
- `initial_sl` — stop as re-anchored to the fill
- `final_sl` — stop at the moment of exit (what the trail left it at)
- **`peak`** — most favourable price reached. For BUY the highest bid, for SELL
  the lowest ask. This is the MFE measurement and the most useful column after
  `profit`.
- `bars_held` — int minutes, always 0 here because trades last seconds

### Duplicate rows

`oco_trades.csv` accumulated across restarts in early versions. **Always
de-duplicate on `(ticket, closed_at)`** — the scripts do this. Raw rows: 2,839,
unique: 2,838.

---

## 3. Headline result

```
period        2026-11-19 .. 2026-12-03  (broker time)
usable days   2026-12-01, 12-02, 12-03   (the other two had <40 trades)
trades        2,838
net           +394.90 USD
win rate      63.8%
avg win       +2.87
avg loss      -4.68
profit factor 1.08
median hold   9 s      51% of trades close in under 10 s
```

### ⚠️ The single most important caveat

```
2026-12-01    637 trades    -125.41   -27.7% of net
2026-12-02    517 trades    -264.55   -58.4% of net
2026-12-03  1,624 trades    +842.75   186.1% of net
```

**Two of the three days lost money. One day produced 186% of the total.**
Any "profitable hour" claim derived from the full set is contaminated by
2026-12-03. That is why `stability.py` exists — run it before trusting any
hourly cut.

---

## 4. Hourly profitability (broker time, full set)

Sorted worst to best. `PF` = profit factor = gross win / gross loss.

| hour | trades | net $ | win% | PF | verdict |
|---|---:|---:|---:|---:|---|
| **10:00** | 162 | **−118.11** | 58.0 | 0.64 | ❌ worst |
| **08:00** | 220 | **−92.39** | 57.7 | 0.79 | ❌ |
| **07:00** | 145 | **−63.81** | 57.2 | 0.76 | ❌ |
| 18:00 | 55 | −42.43 | 63.6 | 0.60 | ❌ |
| 03:00 | 56 | −34.90 | 57.1 | 0.68 | ❌ |
| 21:00 | 27 | −28.75 | 55.6 | 0.43 | ❌ |
| 02:00 | 50 | −26.80 | 54.0 | 0.76 | ❌ |
| 23:00 | 18 | −23.45 | 50.0 | 0.35 | ❌ |
| 01:00 | 35 | −23.30 | 60.0 | 0.64 | ❌ |
| 19:00 | 45 | −17.45 | 60.0 | 0.79 | ❌ |
| 06:00 | 67 | −1.80 | 65.7 | 0.98 | ❌ |
| 05:00 | 122 | +0.15 | 65.6 | 1.00 | ⚠️ flat |
| 22:00 | 41 | +22.77 | 70.7 | 1.71 | ⚠️ thin |
| 20:00 | 37 | +30.74 | 73.0 | 1.68 | ⚠️ thin |
| 04:00 | 235 | +33.30 | 62.1 | 1.08 | ⚠️ thin |
| 17:00 | 62 | +40.49 | 67.7 | 1.38 | ⚠️ thin |
| 11:00 | 142 | +51.31 | 69.7 | 1.25 | ✅ |
| 16:00 | 176 | +54.27 | 64.8 | 1.18 | ✅ |
| 09:00 | 131 | +56.84 | 63.4 | 1.27 | ✅ |
| 13:00 | 206 | +63.52 | 68.9 | 1.21 | ✅ |
| 14:00 | 185 | +165.17 | 64.3 | 1.54 | ✅ |
| 12:00 | 254 | +169.78 | 69.7 | 1.47 | ✅ |
| 15:00 | 367 | +179.75 | 65.4 | 1.29 | ✅ |

Totals: 11 negative hours costing **−473.19**; the rest made **+868.09**.

---

## 5. The only defensible cut

`stability.py` checks whether an hour is negative on **every** usable day. That
is the strongest test three days can support.

```
HOURS NEGATIVE ON ALL 3 DAYS
  07:00   mean -20.17/day   total -60.51
  10:00   mean -36.73/day   total -110.20

HOURS POSITIVE ON ALL 3 DAYS
  (none)
```

**That is the entire finding.** Twelve others look bad or good on the aggregate
but are not consistent, so they are noise at this sample size.

### What-if, on the 3-day window

```
trade everything                     +452.79   (2,778 trades)
drop 07:00 and 10:00                 +623.50   (2,477 trades)
trade ONLY the always-positive hours   (none exist)
```

**Removing those two hours adds +170.71 (+38%)** and removes 301 trades.
That is a real, if modest, edge.

---

## 6. Directional asymmetry — the bigger lever

```
BUY   n=1,487  net=+415.28  win%=64.8  PF=1.17
SELL  n=1,291  net= +37.51  win%=63.0  PF=1.02
```

**BUY carries essentially all the profit.** SELL is at PF 1.02 — break-even
after 1,291 trades. The win rates are nearly identical (64.8 vs 63.0), so the
difference is entirely in the *size* of wins vs losses, not the hit rate.

Worst hours are mostly a SELL problem:

```
hour    BUY net    SELL net    BUY win%  SELL win%
07:00      -3.45     -60.36        60.0      53.8
08:00     +15.33    -107.72        62.0      52.5
10:00    -120.45      +2.34        51.1      67.6
```

08:00 is a SELL-only loss. 10:00 is a BUY-only loss. They are different
problems, not one "bad session".

---

## 7. How the money is lost

```
losers                 968  (34.1% of trades)
full stops (<= -5.00)  944  = 98% of all losers
losses beyond -5.00     17
total lost           -4,802.80
biggest win              +52.80
biggest loss             -10.00
```

**98% of losses are the full 10-pip stop.** There is no partial loss; the
strategy is binary — either the trail protected you or you paid $5.

### P&L distribution

```
bucket          n      share     sum
<-5           944     33.3%   -4,780.48
-5..-2          3      0.1%       -6.91
-2..0          79      2.8%      -15.41
0..2          971     34.2%     +714.17
2..5          518     18.3%   +1,655.75
>5            323     11.4%   +2,827.78
```

The structure is: a third of trades pay $5, a third make under $2, and the
profit lives in the **29.7%** that exceed $2. Protecting that tail is the
whole game.

---

## 8. MFE — how far trades actually run

This sets the maximum useful trail distance. Recorded `peak` per trade:

```
p25  0.4 pips   ($0.20)
p50  3.8 pips   ($1.90)
p75  8.2 pips   ($4.09)
p90 15.0 pips   ($7.50)
p95 19.9 pips   ($9.97)
p99 41.0 pips  ($20.48)

reaching +2 pips    67.7%
reaching +5 pips    41.8%
reaching +10 pips   19.2%
```

Half of all trades never move 4 pips in your favour. **A trail wider than
~4 pips needs a move that only 50% of trades produce.** This is why widening
`trail_distance` monotonically reduced profit in the earlier sweep — see
`analysis/broker-compare/trail_sim.py`.

---

## 9. How to reproduce

```powershell
cd E:\PROJECTS\MT5
E:\Python\python.exe analysis\vantage\analyse.py      # full report
E:\Python\python.exe analysis\vantage\stability.py    # per-day stability  <- run this second
```

Both read only `oco_trades.csv`. No network, no MT5 terminal, no dependencies
beyond pandas + numpy.

### Reading the SQLite directly

```bash
# oco.db is a plain SQLite file
sqlite3 analysis/vantage/oco.db ".tables"
sqlite3 analysis/vantage/oco.db "SELECT COUNT(*), SUM(profit) FROM trades;"
sqlite3 analysis/vantage/oco.db "SELECT * FROM events WHERE type='config' LIMIT 20;"
```

`sqlite3` is not installed on the MT5 VPS — run this locally, or use
`python -c "import sqlite3; ..."`.

### Reading the journals

Both log directories are **UTF-16LE**:

```bash
iconv -f UTF-16LE -t UTF-8 analysis/vantage/MQL5-logs/20261203.log \
  | tr -d '\r' | grep -E 'setup candle|re-anchored|trail' | head -40
```

`MQL5-logs` holds EA decisions (`setup candle=... reference=... buy=... sell=...`).
`terminal-logs` holds broker truth (`order #N ... done`, `deal #N ... (based on order #N)`).
Use the terminal log to measure slippage: `order` price vs `deal` price.

---

## 10. Adding new brokers

The same pipeline works for any archive. To compare a new account:

1. Archive it to `/var/lib/oco-control/archive/<login>_<broker>-<ts>/` on the VPS
   (see `SKYRISS_MIGRATION.md` §5 for the exact command sequence).
2. Download and extract into `analysis/<broker>/`.
3. Copy `analyse.py` and `stability.py`, change `CSV` and the units block
   (`USD_PER_PIP`, `PIP`) at the top.
4. **Re-verify the units** — contract size differs per broker:
   - Vantage / XM: 100 oz, so 1 pip at 0.05 lots = $0.50
   - Skyriss `XAUUSD.c`: **1 oz**, so 1 pip at 0.05 lots = $0.005

Getting that wrong scales every dollar figure by 100.

Existing comparison work: `analysis/broker-compare/`
(`compare.py` Vantage vs XM, `slip_and_be.py` fill quality, `trail_sim.py` trail sweep).

---

## 11. Known limitations — do not over-read this

1. **Three usable days.** Not enough to establish an hourly edge. The two
   "always negative" hours rest on 3 observations each.
2. **One day dominates.** 2026-12-03 is 186% of the net. Remove it and the run
   is a small loss.
3. **Demo account.** Fills on a demo feed are typically cleaner than live. Real
   slippage will be worse, which moves `avg_loss` and shrinks the edge.
4. **`bars_held` is always 0** — the field is minute-granular and these trades
   last seconds. Use `closed_at - opened_at` for duration.
5. **No spread column in this CSV.** The XM archive had one; Vantage did not.
   Spread impact has to be inferred from `entry` vs the pending level in the
   journal, not measured per trade.
6. **Timestamps are broker time, not UTC.** Verified UTC+2 for this account.

---

## 12. If you extend this, do these first

- **Per-day, per-hour pivot** (already in `stability.py`) — never trust an
  aggregate hourly number without it.
- **Split BUY vs SELL for every hour.** The two bad hours failed on opposite
  sides, so a single "session" filter would fix neither.
- **Correlate with MFE.** An hour that loses money because MFE is small is a
  volatility problem; one that loses with normal MFE is a direction problem.
- **Break-even maths per subset.** With payoff 0.61:1 you need 62% wins. Any
  hour below that needs a structural change, not a filter.
