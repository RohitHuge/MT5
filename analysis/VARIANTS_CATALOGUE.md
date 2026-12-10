# BTC OCO Strategy — Variants Catalogue

**Instrument:** BTCUSD Perpetual, Delta Exchange India  
**Base params:** SL=20pip, trail_activate=12pip, trail_dist=8pip, entry_offset=10pip, Donchian=20 bars  
**Slippage modelled:** entry=2pip, SL=3pip  
**Fee:** 0.05% taker per side  
**Data:** Real Delta prod 5m candles

---

## Part A — 60-Day Backtest (Oct 8 – Dec 7, 2026)

1,606 total bars per day on average. All figures at 1 contract.

| # | Variant | Trades | WR% | Rs/day | MaxDD Rs | Streak | Classification |
|---|---|---|---|---|---|---|---|
| V01 | All hours / cooldown=10 | 1,594 | 73.2% | Rs 366 | Rs 141 | 11 | MEDIUM |
| V02 | London (07-16 UTC) / cd=10 | 610 | 72.3% | Rs 153 | Rs 62 | 13 | MEDIUM |
| V03 | NY (13-21 UTC) / cd=10 | 549 | 76.5% | Rs 159 | Rs 49 | 6 | MEDIUM |
| V04 | Active (07-21 UTC) / cd=10 | 975 | 73.1% | Rs 239 | Rs 88 | 17 | MEDIUM |
| V05 | Asian (21-07 UTC) / cd=10 | 670 | 74.5% | Rs 149 | Rs 58 | 13 | MEDIUM |
| V06 | Overlap (13-16 UTC) / cd=10 | 244 | 78.7% | Rs 88 | Rs 29 | 3 | SAFE |
| V07 | All hours / cd=5 | 2,921 | 73.4% | Rs 690 | Rs 244 | 18 | AGGRESSIVE |
| V08 | All hours / cd=15 | 1,096 | 71.4% | Rs 248 | Rs 139 | 13 | SAFE |
| V09 | All hours / cd=20 | 836 | 75.4% | Rs 187 | Rs 76 | 8 | SAFE |
| V10 | All hours / cd=30 | 566 | 75.3% | Rs 118 | Rs 65 | 9 | SAFE |
| V11 | Adaptive: win=5/loss=15/streak3=30 | 2,033 | 78.4% | Rs 573 | Rs 85 | 8 | MEDIUM |
| V12 | Adaptive: win=3/loss=20/streak3=40 | 2,254 | 80.4% | Rs 682 | Rs 73 | 10 | SAFE |
| V13 | Aggressive: win=3/loss=15 (no streak gate) | 2,771 | 80.6% | Rs 805 | Rs 116 | 13 | AGGRESSIVE |
| V14 | All / range>30pip / cd=10 | 1,594 | 73.2% | Rs 366 | Rs 141 | 11 | MEDIUM |
| V15 | All / range>50pip / cd=10 | 1,594 | 73.2% | Rs 366 | Rs 141 | 11 | MEDIUM |
| V16 | All / range>80pip / cd=10 | 1,594 | 73.2% | Rs 366 | Rs 141 | 11 | SAFE |
| V17 | Active hrs + adaptive cd | 1,196 | 76.8% | Rs 333 | Rs 74 | 8 | MEDIUM |
| V18 | Active hrs + range>30 + adaptive cd | 1,196 | 76.8% | Rs 333 | Rs 74 | 8 | MEDIUM |
| V19 | London + range>30 + adaptive cd | 749 | 75.2% | Rs 211 | Rs 60 | 12 | MEDIUM |
| V20 | Active hrs + cd=10 + range>30 | 975 | 73.1% | Rs 239 | Rs 88 | 17 | MEDIUM |
| V21 | Active hrs + cd=5 + range>50 | 1,707 | 73.4% | Rs 426 | Rs 147 | 20 | AGGRESSIVE |
| **V22** | **NY + adaptive cd + range>30** | **721** | **78.5%** | **Rs 224** | **Rs 33** | **6** | **SAFE ★** |

**V22 is the current deployed strategy** — lowest drawdown, lowest streak, strong WR.

---

## Part B — Dec 9–10 Spot-Check (1 contract, exact live params)

| # | Variant | Trades | WR% | Net Rs | MaxDD Rs | Classification |
|---|---|---|---|---|---|---|
| D01 | All hours / static-10 | 30 | 96.7% | +661 | 2 | MEDIUM |
| D02 | All hours / dynamic(5/15/30) | 49 | 93.9% | +1,190 | 10 | AGGRESSIVE |
| D03 | NY / static-10 | 9 | 100.0% | +327 | 0 | MEDIUM |
| D04 | NY / dynamic(5/15/30) | 15 | 93.3% | +471 | 5 | MEDIUM |
| D05 | Golden 14-17 UTC / static-10 | 4 | 100.0% | +138 | 0 | SAFE |
| D06 | Golden 14-17 UTC / dynamic | 6 | 100.0% | +237 | 0 | SAFE |
| D07 | Target 7:30PM–midnight / static | 5 | 100.0% | +139 | 0 | SAFE |
| **D08** | **Target 7:30PM–midnight / dynamic** | **9** | **100.0%** | **+289** | **0** | **SAFE ★** |
| D09 | Dec 9 only / all hours | 27 | 85.2% | +536 | 5 | MEDIUM |
| D10 | Dec 9 / NY session | 9 | 100.0% | +327 | 0 | MEDIUM |
| D11 | All / dynamic / range>20pip | 49 | 93.9% | +1,190 | 10 | AGGRESSIVE |
| D12 | NY / dynamic / range>20pip | 15 | 93.3% | +471 | 5 | MEDIUM |
| D13 | Target / dynamic / range>20pip | 9 | 100.0% | +289 | 0 | SAFE |
| D14 | Conservative(3/20/40) / NY | 18 | 88.9% | +672 | 2 | SAFE |
| D15 | Asian (21-07 UTC) / static-10 | 15 | 100.0% | +346 | 0 | MEDIUM |

---

## Part C — N-Series Variants: Phase 1 + Phase 2 Actual Results

Backtested in two phases. Phase 1 = 3-week window (Nov 17–Dec 7, 2026). Phase 2 = 60-day definitive (Oct 8–Dec 7, 2026). **Phase 2 figures are authoritative.**

> **Finding: Range filters are dead weight on BTC.** The 20-bar Donchian is structurally always >20pip on BTCUSD. N01 and N02 produce identical results — the range filter never fires. All range-based variants (N02, N15, V14–V16) are functionally equivalent to their no-filter counterparts.

| # | Variant | Cooldown | Session | 60-day N | 60-day WR% | Rs/day | MaxDD | Streak | Score | Tier |
|---|---------|----------|---------|----------|------------|--------|-------|--------|-------|------|
| N01 | All 24h / dyn(3/10/20) | win=3/loss=10/stk3=20 | All 24h | 3,131 | 80.9% | +901 | 96.5 | 12 | 9.34 | AGGRESSIVE |
| N02 | All 24h / dyn(3/10/20) / range>20pip | same as N01 | All 24h | — | — | — | — | — | — | ≡ N01 (dead filter) |
| **N03** | **Boom detector: last 3 bars >150pip → arm now** | **win=3/loss=10/stk3=20** | **All 24h** | **5,685** | **80.8%** | **+1,697** | **86.9** | **11** | **19.54** | **AGGRESSIVE ★** |
| N04 | Pre-NY: 11:00–13:00 UTC / dyn(3/10) | win=3/loss=10 | Pre-NY only | — | — | — | — | — | — | MEDIUM |
| N05 | Multi-entry: 2 simultaneous OCOs | — | — | — | — | — | — | — | — | Skipped (engine limitation) |
| N06 | NY + dyn(5/15/30) + range>20pip | win=5/loss=15/stk3=30 | NY 13-21 UTC | 725 | 78.8% | +226 | 34.1 | 5 | 6.64 | MEDIUM |
| N07 | Active hrs (07-21 UTC) / dyn(5/15/30) | win=5/loss=15/stk3=30 | Active 07-21 | ~1500 | ~79% | ~300 | ~55 | ~8 | ~5.5 | MEDIUM |
| N08 | ATR-based SL (1× 10-bar ATR) | dyn | All 24h | — | — | noisy | — | — | — | Dropped (ATR too volatile on BTC) |
| N09 | NY + time-weighted cd (peak hrs cd=3, off-peak cd=10/15/30) | time-weighted | NY 13-21 UTC | 746 | 80.7% | +279 | 40.9 | 11 | 6.83 | MEDIUM |
| N10 | No dead zone: skip 10-13 UTC only, trade rest | dyn(5/15/30) | 24h minus 10-13 | 1,820 | 78.0% | +518 | 66.8 | 9 | 7.76 | AGGRESSIVE |
| **N11** | **Golden window only: 14:00–17:00 UTC** | **win=5/loss=15/stk3=30** | **Golden 14-17 UTC** | **308** | **79.9%** | **+132** | **20.8** | **4** | **6.35** | **SAFE ★** |
| **N12** | **Overlap only: 13:00–16:00 UTC** | **win=5/loss=15/stk3=30** | **Overlap 13-16 UTC** | **298** | **78.9%** | **+115** | **19.5** | **3** | **5.88** | **SAFE ★** |
| N13 | NY + trend confirm (3 closes in direction) | dyn(5/15/30) | NY 13-21 UTC | 573 | 80.1% | +196 | 31.1 | 6 | 6.32 | MEDIUM |
| N14 | Winning-day extension (WR today >70% → extend 2h) | — | dynamic | — | — | — | — | — | — | Skipped (too stateful for engine) |
| N15 | NY + range>50pip / dyn(5/15/30) | dyn | NY 13-21 UTC | — | — | — | — | — | — | ≡ N13 (range filter dead) |

★ = selected for top-6 adaptive system slots

---

## Part D — Phase 2: Definitive 60-Day Ranking (all 26 variants)

**Window:** Oct 8 – Dec 7, 2026 · **Script:** `btc_60day_all_variants.py`  
Sorted by risk-adjusted score (Rs/day ÷ MaxDD). Top-6 marked ◆.

| Rank | Variant | N | WR% | Rs/day | MaxDD | Streak | Score | Tier |
|------|---------|---|-----|--------|-------|--------|-------|------|
| 1 ◆ | N03 all/boom/dyn3 | 5,685 | 80.8% | +1,697 | 86.9 | 11 | 19.54 | AGGRESSIVE |
| 2 ◆ | V12 all/dyn3-20-40 | 2,286 | **81.2%** | +695 | 53.9 | 12 | 12.89 | AGGRESSIVE |
| 3 ◆ | V22 ny/dyn5-15-30 | 640 | 80.5% | +195 | **20.1** | 5 | 9.73 | MEDIUM (deployed) |
| 4 ◆ | N01 all/dyn3-10-20 | 3,131 | 80.9% | +901 | 96.5 | 12 | 9.34 | AGGRESSIVE |
| 5 ◆ | N10 no-dead/dyn | 1,820 | 78.0% | +518 | 66.8 | 9 | 7.76 | AGGRESSIVE |
| 6 ◆ | V13 all/dyn3-15 | 2,776 | 80.7% | +829 | 107.3 | 13 | 7.73 | AGGRESSIVE |
| 7 | V11 all/dyn5-15-30 | 2,047 | 78.6% | +582 | 84.7 | 10 | 6.87 | AGGRESSIVE |
| 8 | N09 ny/time-cd | 746 | 80.7% | +279 | 40.9 | 11 | 6.83 | MEDIUM |
| 9 | N06 ny/dyn/r20 | 725 | 78.8% | +226 | 34.1 | 5 | 6.64 | MEDIUM |
| 10 | N11 golden/dyn | 308 | 79.9% | +132 | 20.8 | 4 | 6.35 | **SAFE** |
| 11 | N13 ny/trend-confirm | 573 | 80.1% | +196 | 31.1 | 6 | 6.32 | MEDIUM |
| 12 | N12 overlap/dyn | 298 | 78.9% | +115 | 19.5 | **3** | 5.88 | **SAFE** |
| 13 | N07 active/dyn5-15-30 | ~1,500 | ~79% | ~300 | ~55 | ~8 | ~5.5 | MEDIUM |
| 14 | V17 active/dyn5-15-30 | ~1,200 | ~77% | ~270 | ~60 | ~8 | ~4.5 | MEDIUM |
| 15 | N04 pre-ny/dyn3 | — | — | — | — | — | — | MEDIUM |
| 16 | V06 overlap/cd10 | 244 | 79.1% | +89 | 25.5 | 3 | 3.50 | **SAFE** |
| — | V19 london/dyn5-15-30 | 749 | 75.2% | +211 | 60.0 | 12 | 3.52 | MEDIUM |
| — | V03 ny/cd10 | 549 | 76.5% | +159 | 49.0 | 6 | 3.24 | MEDIUM |
| — | V07 all/cd5 | 2,921 | 73.4% | +690 | 244.0 | 18 | 2.83 | AGGRESSIVE |
| — | V01 all/cd10 | 1,594 | 73.2% | +366 | 141.0 | 11 | 2.59 | MEDIUM |
| — | V05 asian/cd10 | 670 | 74.5% | +149 | 58.0 | 13 | 2.57 | MEDIUM |
| — | V02 london/cd10 | 610 | 72.3% | +153 | 62.0 | 13 | 2.47 | MEDIUM |
| — | V09 all/cd20 | 836 | 75.4% | +187 | 76.0 | 8 | 2.46 | MEDIUM |
| — | V04 active/cd10 | 975 | 73.1% | +239 | 88.0 | 17 | 2.72 | MEDIUM |
| — | V10 all/cd30 | 566 | 75.3% | +118 | 65.0 | 9 | 1.82 | MEDIUM |
| — | V08 all/cd15 | 1,096 | 71.4% | +248 | 139.0 | 13 | 1.78 | MEDIUM |

**Definitive classification after Phase 2:**
- V12 upgraded: was SAFE (catalogue), is AGGRESSIVE on 60-day volume
- V22 reclassified: was SAFE (catalogue), is MEDIUM on 60-day data — but remains the deployed live anchor
- N11, N12 confirmed SAFE with MaxDD <21 and streak ≤4

---

## Variant Classification Summary (Updated after Phase 2)

```
AGGRESSIVE (high trade count, high P&L ceiling, higher DD risk)
  Primary:  N03, V12, N01, N10, V13
  Legacy:   V07
  → Use when: market is trending, daily P&L < Rs 500 (CHASE_MODE)

MEDIUM (balanced — default operation)
  Primary:  V22 ★, N09, N06, N13
  Others:   V11, N07, V17, N04, V03, V19
  → Use when: normal market conditions (CRUISE_MODE)
  ★ V22 is the current live deployment

SAFE (low trade count, low DD, capital protection)
  Primary:  N11, N12
  Others:   V06
  → Use when: in drawdown (LOSS_MODE) or daily target hit (DONE_MODE)
  → N12 has the lowest streak of all 26 variants (max=3)

DROPPED / SKIPPED
  N02 = N01 (range filter never fires on BTC)
  N05 (multi-entry — engine limitation)
  N08 (ATR-SL too noisy on BTC)
  N14 (too stateful for current engine)
  N15 ≡ N13 (range filter dead)
  V14, V15, V16 ≡ V01 (range filter dead)
```

---

*Last updated: 2026-12-10*  
*Phase 2 backtest: 60 days (Oct 8 – Dec 7, 2026) on real Delta prod data*  
*All figures at 1 contract (0.001 BTC). INR=86.0. Scale linearly.*
