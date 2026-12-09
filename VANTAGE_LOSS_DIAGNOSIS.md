# Vantage Bot — Loss Diagnosis & Early-Exit Feasibility

**Date:** 2026-12-09
**Account:** `26396767` VantageMarkets-Demo (`.mt5`, ports 8002/8003)
**Data:** `analysis/vantage2/oco_trades_v3.csv` — 3,720 trades, 2026-12-04 → 2026-12-09

---

## 0. Answer in one paragraph

The bot risks **$5.00** to win **$2.41**. That needs a **64.9%** win rate; it delivers **63.6%**.
It is **1.3 percentage points** short. The cause is structural: **98% of losing trades never
reach +2 pips**, so the trailing stop never engages and they die at the full stop. You cannot
filter these out at entry — the information only exists *after* the trade resolves. An early
cut is the right instinct but **cannot be priced from the current data** because the CSV does
not record how far a trade went against us (MAE). I have added MAE logging to the EA so this
becomes answerable after one more day of data.

---

## 1. The exact reason

```
winners   2,237   avg +2.41   total +5,385.97
losers    1,280   avg -4.46   total -5,703.00
payoff              0.54:1
win rate needed    64.9%
win rate actual    63.6%
                    ↑ 1.3pp short
```

### 98% of losers never earn anything

```
losers that NEVER reached +2 pips   1,193  (98%)   cost -5,620
losers that DID reach +2 pips          22   (2%)   cost    -83
```

The trail activates at `profit >= 2 pips`. The stop is 10 pips. **A trade must move 20% of
the way to its target immediately, or it never gets a chance to trail.**

### Why the 1.3pp gap

| dimension | worst | best |
|---|---|---|
| hour (broker) | 08:00 −$135, 18:00 −$115 | 03:00 +$128, 15:00 +$100 |
| direction | SELL −$287 (PF 0.90) | BUY −$30 (PF 1.00) |
| day | 12-08 −$246 | 12-07 −$43 |

SELL is 90% of the loss. Its win rate is fine (62.7%) — the **exit** is the problem, not the signal.

**12-04 is excluded** from all of this: 31.5% win rate, 9 losses past the $5 stop, one
1,067-point gap. That was the account-migration day, not strategy behaviour.

---

## 2. Can we predict which trades will lose?

### 2.1 The perfect separator exists — but it is hindsight

```
MFE <  1 pip : n=1,057   net -4,965.04   win%   0.1
MFE >= 1 pip : n=2,460   net +4,648.01   win%  90.9
```

**A clean split.** MFE = maximum favourable excursion = the best price the trade ever reached.

**You cannot trade this.** MFE is measured at the end. At entry you do not know whether the
trade will reach 1 pip or 0. It is a *target*, not a *filter*: "get to +1 pip and you almost
always win."

### 2.2 Losers are fast — so a time-based cut is too late

```
loser duration     share   cumulative
0-5s               26.3%      26.3%
5-10s              21.7%      48.0%
10-20s             23.3%      71.3%
20-30s             11.2%      82.5%
30-60s             12.2%      94.7%
```

**48% of losers are dead within 10 seconds. 71% within 20.** A cut that waits 30 s has already
let four fifths of them hit the stop.

### 2.3 Losses are independent — "stop after N losses" will not help

```
observed runs        1,644
expected if random   1,629.3
z-score              +0.54   -> INDEPENDENT
mean losing run      1.56  (expected 1.57)
autocorrelation lag1 -0.009
```

*(This corrects an earlier intermediate result that wrongly reported "CLUSTERED" — the formula
for expected run length was wrong. The correct expectation for a loss run is `1/(1-q)`.)*

**Conclusion: there is no streak pattern to exploit.** Stopping after 3 losses would just
skip random trades.

### 2.4 The trade after a loss is not worse

```
after a LOSS   n=1,280   net -105.11   win% 64.2
after a WIN    n=2,236   net -209.92   win% 63.3
```

Slightly *better* after a loss. No signal.

---

## 3. What an early cut would need — and why it cannot be priced yet

To price "close if losing after N seconds" or "cut at −X pips" you need **MAE** (maximum
adverse excursion): how far each trade went against you before it closed.

**The CSV does not have it.** Columns are:
`ticket,direction,entry,initial_sl,final_sl,peak,exit_price,reason,lots,profit,opened_at,closed_at,bars_held`

`peak` is the best price. The worst price was never recorded.

**Tick files on the VPS only cover 2026-10 and 2026-11** (`202610.tkc`, `202611.tkc`). Dec 7–9
are not on disk, so an exact replay is impossible.

### Model estimates (UPPER BOUNDS — do not treat as achievable)

```
stop 10 -> 8 pips   est. +$898      confidence LOW
stop 10 -> 7 pips   est. +$1,505    confidence LOW
stop 10 -> 5 pips   est. +$2,720    confidence LOW
time cut at 10 s    unknown         needs MAE
```

**Why LOW:** these assume the loser set stays the same. In reality a tighter stop also kills
*winners that dipped first* — and we cannot see how many did. The numbers are almost certainly
wrong by a large factor. **Do not act on them.**

---

## 4. The one change with no downside

Move the stop to **breakeven** the first time the trail activates (`trail_lock_breakeven`).

```
losers that reached +2 pips    22
money recovered               +83.00
net -317.03 ->                -234.03
```

**Why it is safe:** it fires only after +2 pips of profit already exists, and it only ever moves
the stop *toward* the entry. It cannot turn a winner into a loser. No assumption required.

**Corrected figure:** earlier I reported $248. That counted all losers, but the lock can only
help a loser that actually activated the trail — 22 trades, $83. The $248 was wrong.

Note this is **not** the fix. It recovers 26% of the loss. It is worth doing because it is free.

---

## 5. What was done

1. **MAE logging added to the EA** (`experts/oco/OcoTypes.mqh`, `OcoStrategy.mqh`).
   The trade CSV now writes four extra columns:

   ```
   mfe_pips, mae_pips, t_to_mfe, t_to_mae
   ```

   Sign convention: positive = in our favour. Compiled 0 errors / 0 warnings.
   **Not yet deployed** to the live terminal.

2. Analysis scripts in `analysis/vantage2/`:

   | script | answers |
   |---|---|
   | `full_diagnosis.py` | by hour / direction / regime / loss shape |
   | `early_exit_feasibility.py` | duration, clustering, MFE percentiles |
   | `mfe_separation.py` | the MFE split and why it is hindsight |
   | `early_cut_model.py` | modelled tighter-stop / time-cut bounds |
   | `runs_test.py` | proper runs test — losses are independent |
   | `filter_test.py` | hour-filter stability per day |
   | `session_filter_test.py` | what the EA's existing session_filter does |
   | `london_test.py` | LONDON_ONLY per-day stability |

3. **Strategy Tester attempted.** Two runs on 2026.12.07–12.08:
   - With EA defaults: 39 trades, "successfully finished"
   - With live config via `[TesterInputs]`: **0 trades**

   `ExpertParameters=` in the ini breaks the tester (known). `[TesterInputs]` is the correct
   form but still produced zero — **unresolved**. Most likely the tester's symbol properties
   differ from live: `InpMaxSpreadPoints=40` may filter everything if the tester reports a
   wider spread, or `SYMBOL_TRADE_STOPS_LEVEL` behaves differently in tester mode.

   **The tester is not yet usable for this strategy.** That must be fixed before any
   parameter change is validated.

---

## 6. Actionable plan

### Do now (no risk, no assumption)

| # | action | expected | confidence |
|---|---|---|---|
| 1 | Deploy MAE logging | enables all future analysis | certain |
| 2 | Deploy breakeven lock | +$83 / 3 days | certain |
| 3 | Run 1 full day, collect MAE | prices every early-exit rule | certain |

### Do next (measured, reversible)

| # | action | expected | confidence |
|---|---|---|---|
| 4 | `session_filter = 3` (LONDON_ONLY, UTC 07–16 = broker 09–18) | +$379 on this sample (−317 → +61) | medium |
| 5 | Re-measure after 3 days | — | — |

**Why LONDON_ONLY:** it is an existing config value, zero code change. It drops exactly the
broker 07:00/08:00/09:00 block (the worst) and the 18:00+ tail.

```
LONDON_ONLY   1,550 trades   +61.50   win 65.3%   PF 1.02
ALL (now)     3,517 trades  -317.03   win 63.6%   PF 0.94
```

Per-day it was **+$158 on 12-07** and **−$96 on 12-08**. Not robust — but better than −$317.

### Do NOT do

- **Do not tighten the stop.** The model says it would help; the model ignores winner dips.
  Until MAE is logged this is a blind bet.
- **Do not add a custom-hours session filter yet.** Needs a code change; LONDON_ONLY is free.
- **Do not disable SELL yet.** −$287 looks tempting, but win rate is 62.7% — this is an exit
  problem, and disabling it removes half the opportunity set.
- **Do not trust any parameter sweep** until the Strategy Tester produces trades.

---

## 7. How to answer the early-exit question properly

Once MAE logging is live for one day:

```powershell
cd E:\PROJECTS\MT5
# then write the analysis against the new columns:
#   mae_pips  -> how far it went against us
#   t_to_mae  -> when that happened
```

The rule to evaluate: *"close at time T if floating P&L < X"*.

With `mae_pips` you can price it exactly:

- a loser whose `mae_pips` is −8 at `t_to_mae` = 6 s would have been cut at −8, not −10
  → saves 2 pips
- a winner whose `mae_pips` is −6 would have been cut too
  → that is the cost

**The whole question reduces to: what fraction of winners dip below −X before recovering?**
That single number decides whether any early-cut rule is viable. It is not in the current data.

---

## 8. Limitations of this report

1. **Three usable days.** Every filter conclusion rests on 3 observations.
2. **12-04 excluded** — migration day, 31.5% win rate, not representative.
3. **No MAE.** All early-exit modelling is a bound, not a backtest.
4. **No spread column.** Vantage CSV lacks it; impact inferred from entry vs pending level.
5. **Broker time = UTC+2.** All "hour" figures are broker hours unless labelled UTC.
6. **Strategy Tester currently yields 0 trades** with the live config. Unresolved.
7. **Demo account.** Real fills will be worse; this flatters the result.

---

## 9. The uncomfortable conclusion

The strategy needs **64.9%** and delivers **63.6%**. Filters move that by 1–2 points on a
3-day sample. **Nothing here makes it profitable** — it moves a losing system toward break-even.

For profit you must change the payoff ratio. Risking $5 to win $2.41 is the root problem, and
that is set by `initial_sl_pips = 10` vs the trail capping wins near `trail_distance`. Fixing it
means either a wider trail (needs trades to run further — median MFE is only 3.4 pips) or a
tighter stop (needs MAE data to price safely).

**Get the MAE data first.** Every path forward is blocked on that one missing measurement.
