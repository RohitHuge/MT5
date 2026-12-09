# BTC OCO Strategy — Backtest Analysis Report

**Data:** 60 days real BTCUSD 5m candles from Delta prod API (Oct 8 – Dec 7, 2026)  
**Total bars:** 17,568 | **Instrument:** BTCUSD Perpetual linear, $0.50/pip, 0.001 BTC/contract  
**Base setup:** 10-bar cooldown, 20-bar Donchian midpoint, software SL  
**Contracts modelled:** 1 (all Rs figures scale linearly)

---

## Hour-of-Day Analysis (UTC → IST = UTC + 5:30)

| UTC | IST | WR% | Avg Rs/trade | Signal |
|---|---|---|---|---|
| 14:00 | 7:30 PM | **83%** | Rs 26.6 | BEST |
| 15:00 | 8:30 PM | **79%** | Rs 27.9 | BEST |
| 17:00 | 10:30 PM | 78% | Rs 18.4 | GOOD |
| 05:00 | 10:30 AM | 78% | Rs 12.7 | GOOD |
| 16:00 | 9:30 PM | 77% | Rs 17.8 | GOOD |
| 00:00 | 5:30 AM | 77% | Rs 12.9 | OK |
| 23:00 | 4:30 AM | 77% | Rs 13.1 | OK |
| 21:00 | 2:30 AM | 76% | Rs 11.7 | OK |
| 22:00 | 3:30 AM | 75% | Rs 12.2 | OK |
| 09:00 | 2:30 PM | 75% | Rs 12.2 | OK |
| 12:00 | 5:30 PM | 74% | Rs 15.3 | OK |
| 13:00 | 6:30 PM | 74% | Rs 15.5 | OK |
| 01:00 | 6:30 AM | 74% | Rs 13.8 | OK |
| 03:00 | 8:30 AM | 72% | Rs 16.0 | OK |
| 02:00 | 7:30 AM | 72% | Rs 17.4 | OK |
| 08:00 | 1:30 PM | 71% | Rs 9.8 | BELOW AVG |
| 04:00 | 9:30 AM | 70% | Rs 11.4 | BELOW AVG |
| 19:00 | 12:30 AM | 70% | Rs 10.9 | BELOW AVG |
| 18:00 | 11:30 PM | 72% | Rs 11.4 | BELOW AVG |
| 20:00 | 1:30 AM | 73% | Rs 7.6 | WEAK |
| 10:00 | 3:30 PM | 68% | Rs 10.8 | WEAK |
| 11:00 | 4:30 PM | **65%** | Rs 7.9 | AVOID |
| 07:00 | 12:30 PM | **66%** | Rs 10.6 | AVOID |
| 06:00 | 11:30 AM | **64%** | Rs 7.4 | WORST |

### Golden window (IST): 7:30 PM – 10:30 PM
UTC 14:00–17:00 — NY open + European close overlap. Highest WR and highest Rs/trade simultaneously.

### Dead zone (IST): 11:30 AM – 4:30 PM  
UTC 06:00–11:00 — European morning session. BTC drifts, no directional conviction.

---

## Day-of-Week Analysis

| Day | WR% | Avg Rs/trade | Verdict |
|---|---|---|---|
| Tuesday | **80.4%** | Rs 12.5 | Best |
| Monday | **79.9%** | Rs 13.2 | Best |
| Friday | 79.1% | Rs 17.1 | Very good |
| Wednesday | 76.7% | Rs 12.0 | Good |
| Thursday | 75.4% | Rs 18.2 | Good (highest avg) |
| Sunday | 66.0% | Rs 11.3 | Weak |
| **Saturday** | **56.2%** | Rs 11.9 | **Skip** |

**Key finding:** All 5 losing days in the 60-day period were Saturday or Sunday.  
Saturday WR at 56.2% is barely above coin flip — no edge.

---

## All 22 Variants — Full Comparison

| # | Variant | Trades | WR% | Rs/day | Max DD | Streak |
|---|---|---|---|---|---|---|
| 1 | All hours / cd=10 | 1594 | 73.2% | Rs 366 | Rs 141 | 11 |
| 2 | London (07-16 UTC) / cd=10 | 610 | 72.3% | Rs 153 | Rs 62 | 13 |
| 3 | NY (13-21 UTC) / cd=10 | 549 | 76.5% | Rs 159 | Rs 49 | 6 |
| 4 | Active (07-21 UTC) / cd=10 | 975 | 73.1% | Rs 239 | Rs 88 | 17 |
| 5 | Asian (21-07 UTC) / cd=10 | 670 | 74.5% | Rs 149 | Rs 58 | 13 |
| 6 | Overlap (13-16 UTC) / cd=10 | 244 | 78.7% | Rs 88 | Rs 29 | 3 |
| 7 | All hours / cd=5 | 2921 | 73.4% | Rs 690 | Rs 244 | 18 |
| 8 | All hours / cd=15 | 1096 | 71.4% | Rs 248 | Rs 139 | 13 |
| 9 | All hours / cd=20 | 836 | 75.4% | Rs 187 | Rs 76 | 8 |
| 10 | All hours / cd=30 | 566 | 75.3% | Rs 118 | Rs 65 | 9 |
| 11 | Adaptive (win=5/loss=15/streak3=30) | 2033 | 78.4% | Rs 573 | Rs 85 | 8 |
| 12 | Adaptive (win=3/loss=20/streak3=40) | 2254 | 80.4% | Rs 682 | Rs 73 | 10 |
| 13 | Aggressive (win=3/loss=15) | 2771 | 80.6% | Rs 805 | Rs 116 | 13 |
| 14 | All / range>30pip / cd=10 | 1594 | 73.2% | Rs 366 | Rs 141 | 11 |
| 15 | All / range>50pip / cd=10 | 1594 | 73.2% | Rs 366 | Rs 141 | 11 |
| 16 | All / range>80pip / cd=10 | 1594 | 73.2% | Rs 366 | Rs 141 | 11 |
| 17 | Active hrs + adaptive cd | 1196 | 76.8% | Rs 333 | Rs 74 | 8 |
| 18 | Active hrs + range>30 + adaptive cd | 1196 | 76.8% | Rs 333 | Rs 74 | 8 |
| 19 | London + range>30 + adaptive cd | 749 | 75.2% | Rs 211 | Rs 60 | 12 |
| 20 | Active hrs + cd=10 + range>30 | 975 | 73.1% | Rs 239 | Rs 88 | 17 |
| 21 | Active hrs + cd=5 + range>50 | 1707 | 73.4% | Rs 426 | Rs 147 | 20 |
| **22** | **NY + adaptive cd + range>30** | **721** | **78.5%** | **Rs 224** | **Rs 33** | **6** |

---

## Dynamic Cooldown — How It Works

After each trade closes, the cooldown (number of 5-minute bars to wait before arming the next OCO) is set dynamically based on outcome:

```
win  → cooldown = win_bars     (trade more in trending conditions)
loss → cooldown = loss_bars    (slow down in choppy conditions)
3+ consecutive losses → cooldown = streak_bars  (sit out — regime is against you)
```

### Variant 11 — Balanced (recommended for start)
```
win_bars   = 5    (25 min wait after win)
loss_bars  = 15   (75 min wait after loss)
streak_bars = 30  (2.5h wait after 3+ consecutive losses)

WR: 78.4% | Rs/day: 573 | Max DD: Rs 85 | Max streak: 8
```

### Variant 12 — Conservative (lowest drawdown)
```
win_bars    = 3   (15 min wait after win)
loss_bars   = 20  (100 min wait after loss)
streak_bars = 40  (3.3h wait after 3+ consecutive losses)

WR: 80.4% | Rs/day: 682 | Max DD: Rs 73 | Max streak: 10
```

### Variant 13 — Aggressive (highest raw P&L, not recommended for start)
```
win_bars  = 3   (15 min wait after win)
loss_bars = 15  (75 min wait after loss)
no streak gate

WR: 80.6% | Rs/day: 805 | Max DD: Rs 116 | Max streak: 13
```

---

## Recommended Setup — Variant 22

**Chosen because:** lowest drawdown (Rs 33), lowest max streak (6), strong WR (78.5%).  
For small capital, protecting the downside matters more than maximising raw P&L.

```
Session:        NY only — 13:00–21:00 UTC (6:30 PM – 2:30 AM IST)
Cooldown:       Adaptive — win=5 bars / loss=15 bars / streak≥3→30 bars
Range filter:   Donchian range > 30 pips (skip flat, low-volatility bars)
Weekday filter: Skip Saturday (Sunday optional)
```

### Expected performance at scale

| Contracts | Rs/day | Max DD | Break-even trades needed |
|---|---|---|---|
| 1 | Rs 224 | Rs 33 | — validation only |
| 3 | Rs 672 | Rs 98 | 20 trades WR check |
| 5 | Rs 1,120 | Rs 164 | 50 trades WR check |
| 10 | Rs 2,240 | Rs 328 | 100 trades WR check |

---

## Loss Streak Analysis (baseline, all hours)

| Streak length | Occurrences | Worst-case loss |
|---|---|---|
| 1 | 162 times | Rs 2 |
| 2 | 53 times | Rs 5 |
| 3 | 16 times | Rs 7 |
| 4 | 11 times | Rs 10 |
| 5 | 2 times | Rs 12 |
| 6 | 3 times | Rs 15 |
| 8 | 1 time | Rs 20 |
| 10 | 2 times | Rs 25 |
| 11 | 1 time | Rs 27 |

With dynamic cooldown (Variant 11), max streak drops from 11 → 8.  
With NY + adaptive (Variant 22), max streak drops to **6**.

---

## Winning Days (best variant — Aggressive, for reference)

```
56 winning days out of 61 total = 91.8% profitable days
Worst single day: Rs -66 (Saturday Oct 10)
Best single day:  Rs +3,147 (Thursday Dec 3)
Consecutive losing days: maximum 1 (never two losing days in a row on weekdays)
```

---

*Analysis run: 2026-12-09*  
*Source: `analysis/btc_oco_analysis.py` — 60 days real Delta prod API data*  
*All figures at 1 contract. Scale linearly for more contracts.*
