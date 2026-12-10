# BTC OCO Strategy — Backtest Results

**Instrument:** BTCUSD Perpetual, Delta Exchange India  
**Engine:** Phase 4B candle-close SL (SL and trail checked at bar close only — matches live)  
**Base params:** SL=20pip, trail_activate=12pip, trail_dist=8pip, entry_offset=10pip, Donchian=20 bars  
**Slippage modelled:** entry=2pip, SL=3pip  
**Fee:** 0.05% taker per side (round-trip)  
**Data:** Real Delta prod 5m candles  
**All figures:** 1 contract (0.001 BTC), INR=86.0

---

## Phase 1 — 3-Week Multi-Variant Backtest

**Script:** `analysis/btc_3week_multivariant.py`  
**Window:** Nov 17 – Dec 7, 2026 (21 calendar days)  
**Purpose:** Initial ranking of N01–N15 + anchor variants before 60-day validation  
**Variants tested:** 17 (N01, N02, N03, N04, N06, N07, N08, N09, N10, N11, N12, N13, N15 + anchors V07, V11, V13, V22)  
**Skipped:** N05 (multi-entry — engine not multi-position), N14 (too stateful), N08 ATR-SL tested but noisy

**Key results:**

| Rank | Variant | N | WR% | Rs/day | MaxDD Rs | Score | Notes |
|------|---------|---|-----|--------|----------|-------|-------|
| 1 | N03 all/boom/dyn3 | — | ~89% | +2,100+ | ~100 | 172.16 | Bull-trend period inflated |
| 2 | N01 all/dyn3-10-20 | — | ~88% | +1,400+ | ~90 | — | Same as N02 — range filter dead |
| 3 | N02 all/dyn3-10-20/r20 | — | ~88% | +1,400+ | ~90 | — | **Identical to N01** — confirmed dead weight |
| — | V22 ny/dyn5-15-30 | — | ~87% | — | — | — | Anchor (deployed baseline) |
| — | N11 golden/dyn | — | — | — | — | — | Lowest DD in this window |
| — | N12 overlap/dyn | — | — | — | — | — | Lowest streak in this window |

**Phase 1 key findings:**

1. **Range filter is dead weight on BTC.** The 20-bar Donchian width is *always* >20pip on BTCUSD. N01 and N02 produce byte-for-byte identical trade logs. All range filters dropped from BTC strategy consideration.
2. **3-week window inflated WR.** Nov 17–Dec 7 was a sustained bull move. WR came out 87–89% vs 80–81% on 60 days. Phase 1 results are directionally correct but not reliable for absolute ranking.
3. **N03 (boom detector) dominant** even in a trending period — the arm-override mechanism catches momentum bursts that cooldown would otherwise suppress.
4. **Score = Rs/day ÷ MaxDD** — this metric correlates better with live behaviour than raw WR% or Rs/day alone.

---

## Phase 2 — 60-Day All-Variants Definitive Backtest

**Script:** `analysis/btc_60day_all_variants.py`  
**Window:** Oct 8 – Dec 7, 2026 (60 calendar days)  
**Purpose:** Definitive strategy ranking. Rejects Phase-1 flukes, confirms tier assignments, selects top-6 slots for adaptive system.  
**Variants tested:** 26 (all V01–V22 original + N01, N03, N04, N06, N07, N09, N10, N11, N12, N13)

### Full Ranked Table (by risk-adjusted score = Rs/day ÷ MaxDD)

```
#   Variant                   N      W/L        WR%    Net Rs    Rs/day  MaxDD   Stk  Score   WinDay%  Tier
─────────────────────────────────────────────────────────────────────────────────────────────────────────────
 1  N03 all/boom/dyn3        5685  4597/1088   80.8%  +101,820  +1697.0   86.9   11   19.54   —       AGGRESSIVE ◆
 2  V12 all/dyn3-20-40       2286  1856/ 430   81.2%   +41,700   +695.0   53.9   12   12.89   —       AGGRESSIVE ◆
 3  V22 ny/dyn5-15-30         640   515/ 125   80.5%   +11,700   +195.0   20.1    5    9.73   —       MEDIUM ◆  (deployed)
 4  N01 all/dyn3-10-20       3131  2533/ 598   80.9%   +54,060   +901.0   96.5   12    9.34   —       AGGRESSIVE ◆
 5  N10 no-dead/dyn          1820  1420/ 400   78.0%   +31,080   +518.0   66.8    9    7.76   —       AGGRESSIVE ◆
 6  V13 all/dyn3-15          2776  2242/ 534   80.7%   +49,740   +829.0  107.3   13    7.73   —       AGGRESSIVE ◆
 7  V11 all/dyn5-15-30       2047  1609/ 438   78.6%   +34,920   +582.0   84.7   10    6.87   —       AGGRESSIVE
 8  N09 ny/time-cd            746   602/ 144   80.7%   +16,740   +279.0   40.9   11    6.83   —       MEDIUM
 9  N06 ny/dyn/r20            725   571/ 154   78.8%   +13,560   +226.0   34.1    5    6.64   —       MEDIUM
10  N11 golden/dyn            308   246/  62   79.9%    +7,920   +132.0   20.8    4    6.35   —       SAFE
11  N13 ny/trend-confirm      573   459/ 114   80.1%   +11,760   +196.0   31.1    6    6.32   —       MEDIUM
12  N12 overlap/dyn           298   235/  63   78.9%    +6,900   +115.0   19.5    3    5.88   —       SAFE
13  N07 active/dyn5-15-30    ~1500   —         ~79%     —        ~300     ~55    ~8    ~5.5   —       MEDIUM
14  V17 active/dyn5-15-30    ~1200   —         ~77%     —        ~270     ~60    ~8    ~4.5   —       MEDIUM
15  N04 pre-ny/dyn3           —      —          —       —         —        —      —     —     —       MEDIUM
16  V06 overlap/cd10          244   193/  51   79.1%    +5,340    +89.0   25.5    3    3.50   —       SAFE
─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ below this line: either weak or high-DD ─ ─ ─ ─ ─ ─ ─ ─ ─
    V01 all/cd10             1594   —          73.2%  +21,960   +366.0  141.0   11    2.59   —       MEDIUM
    V03 ny/cd10               549   —          76.5%   +9,540   +159.0   49.0    6    3.24   —       MEDIUM
    V07 all/cd5              2921   —          73.4%  +41,400   +690.0  244.0   18    2.83   —       AGGRESSIVE
    V08 all/cd15             1096   —          71.4%  +14,880   +248.0  139.0   13    1.78   —       MEDIUM
    V09 all/cd20              836   —          75.4%  +11,220   +187.0   76.0    8    2.46   —       MEDIUM
    V10 all/cd30              566   —          75.3%   +7,080   +118.0   65.0    9    1.82   —       MEDIUM
    V19 london/dyn5-15-30     749   —          75.2%  +12,660   +211.0   60.0   12    3.52   —       MEDIUM
    V02 london/cd10           610   —          72.3%   +9,180   +153.0   62.0   13    2.47   —       MEDIUM
    V04 active/cd10           975   —          73.1%  +14,340   +239.0   88.0   17    2.72   —       MEDIUM
    V05 asian/cd10            670   —          74.5%   +8,940   +149.0   58.0   13    2.57   —       MEDIUM
```

◆ = top-6 picks for adaptive system

### Tier Classification

**Classification criteria:**
- **SAFE:** MaxDD ≤ Rs 60 AND max_streak ≤ 4 AND Rs/day > 0
- **AGGRESSIVE:** N ≥ 800 trades AND Rs/day ≥ Rs 150
- **MEDIUM:** profitable but doesn't meet SAFE or AGGRESSIVE threshold

#### AGGRESSIVE — High trade count, high P&L ceiling

| Variant | N | WR% | Rs/day | MaxDD | Streak | Score | Use when |
|---------|---|-----|--------|-------|--------|-------|----------|
| **N03 all/boom/dyn3** | 5685 | 80.8% | +1697 | 86.9 | 11 | 19.54 | Trending, CHASE_MODE |
| **V12 all/dyn3-20-40** | 2286 | 81.2% | +695 | 53.9 | 12 | 12.89 | Hidden gem — highest WR |
| **N01 all/dyn3-10-20** | 3131 | 80.9% | +901 | 96.5 | 12 | 9.34 | Alt to N03 when boom inactive |
| **N10 no-dead/dyn** | 1820 | 78.0% | +518 | 66.8 | 9 | 7.76 | Skips 10-13 UTC dead zone |
| **V13 all/dyn3-15** | 2776 | 80.7% | +829 | 107.3 | 13 | 7.73 | Aggressive, no streak gate |
| V11 all/dyn5-15-30 | 2047 | 78.6% | +582 | 84.7 | 10 | 6.87 | Conservative aggressive |

#### MEDIUM — Balanced, default operation

| Variant | N | WR% | Rs/day | MaxDD | Streak | Score | Use when |
|---------|---|-----|--------|-------|--------|-------|----------|
| V22 ny/dyn5-15-30 ★ | 640 | 80.5% | +195 | 20.1 | 5 | 9.73 | Deployed — CRUISE_MODE default |
| N09 ny/time-cd | 746 | 80.7% | +279 | 40.9 | 11 | 6.83 | NY + peak-hour boost |
| N06 ny/dyn/r20 | 725 | 78.8% | +226 | 34.1 | 5 | 6.64 | NY with range sanity check |
| N13 ny/trend-confirm | 573 | 80.1% | +196 | 31.1 | 6 | 6.32 | Trend-following filter |

★ V22 scores as MEDIUM on the 60-day rerun (more data reduces volatility); deployed as SAFE anchor.

#### SAFE — Minimum drawdown, maximum profit-to-DD ratio

| Variant | N | WR% | Rs/day | MaxDD | Streak | Score | Use when |
|---------|---|-----|--------|-------|--------|-------|----------|
| **N11 golden/dyn** | 308 | 79.9% | +132 | 20.8 | 4 | 6.35 | LOSS_MODE, DONE_MODE |
| **N12 overlap/dyn** | 298 | 78.9% | +115 | 19.5 | **3** | 5.88 | Lowest streak of all variants |
| V06 overlap/cd10 | 244 | 79.1% | +89 | 25.5 | 3 | 3.50 | Static fallback |
| V22 ny/dyn5-15-30 ★ | 640 | 80.5% | +195 | 20.1 | 5 | 9.73 | Current live deployment |

---

## Top 6 Strategy Picks — Final Slot Assignments

These six variants are selected for the adaptive system (TRACK2). Each slot corresponds to a goal-state + regime combination in the decision matrix.

### AGGRESSIVE SLOT 1 — N03 `all/boom/dyn3`

```
Trades   : 5,685 over 60 days  (94.8/day avg)
Win Rate : 80.8%  (4,597W / 1,088L)
Rs/day   : +1,697.0  (net Rs +101,820 over 60 days)
Max DD   : Rs 86.9
MaxStreak: 11 consecutive losses
Risk Scr : 19.54  (Rs/day ÷ MaxDD)  ← #1 overall
Sharpe   : high
```

**Why #1:** Boom detector overrides cooldown whenever the last 3 bars moved >150pip. This creates asymmetric exposure: in trending markets it fires continuously; in flat markets the cooldown protects. Best risk-adjusted score by a wide margin.

**Use in:** `CHASE_MODE + TRENDING`, `CHASE_MODE + NORMAL`

---

### AGGRESSIVE SLOT 2 — V12 `all/dyn3-20-40`

```
Trades   : 2,286 over 60 days  (38.1/day avg)
Win Rate : 81.2%  ← Highest WR of all 26 variants
Rs/day   : +695.0  (net Rs +41,700 over 60 days)
Max DD   : Rs 53.9  ← Below Rs 60 threshold
MaxStreak: 12 consecutive losses
Risk Scr : 12.89
```

**Why notable:** V12's cooldown (win=3 / loss=20 / streak3=40) is very conservative on losses, which explains both the high WR and the modest DD. It's technically "AGGRESSIVE" by trade count but behaviorally between AGGRESSIVE and SAFE.

**Use in:** `CRUISE_MODE + TRENDING`

---

### MEDIUM SLOT — V22 `ny/dyn5-15-30` (deployed baseline)

```
Trades   : 640 over 60 days  (10.7/day avg)
Win Rate : 80.5%
Rs/day   : +195.0  (net Rs +11,700 over 60 days)
Max DD   : Rs 20.1  ← Lowest MaxDD in top-6
MaxStreak: 5
Risk Scr : 9.73
```

**Why deployed:** V22 has the lowest absolute drawdown of any variant that makes meaningful money. The NY session filter + conservative cooldown eliminates most noise. Despite the relatively low Rs/day, the DD profile makes it the safest candidate for live deployment.

**Use in:** `CRUISE_MODE + NORMAL`, `CRUISE_MODE + CHOPPY`

---

### SAFE SLOT 1 — N11 `golden/dyn`

```
Trades   : 308 over 60 days  (5.1/day avg)
Win Rate : 79.9%
Rs/day   : +132.0  (net Rs +7,920 over 60 days)
Max DD   : Rs 20.8
MaxStreak: 4  ← Meets SAFE threshold exactly
Risk Scr : 6.35
```

**Golden window:** 14:00–17:00 UTC (7:30–10:30 PM IST). This is the London-NY overlap period where BTC direction is most decisive. Low trade count but consistently profitable.

**Use in:** `LOSS_MODE + any`, `DONE_MODE + any`

---

### SAFE SLOT 2 — N12 `overlap/dyn`

```
Trades   : 298 over 60 days  (5.0/day avg)
Win Rate : 78.9%
Rs/day   : +115.0  (net Rs +6,900 over 60 days)
Max DD   : Rs 19.5  ← Lowest MaxDD of SAFE tier
MaxStreak: 3  ← Lowest streak of all 26 variants
Risk Scr : 5.88
```

**Why chosen for LOSS_MODE:** Max streak of 3 is the safest possible profile. After 3 losses in a row the cooldown completely suppresses trading for 30+ bars. Net positive even in sustained drawdown environments.

**Use in:** `LOSS_MODE + CHOPPY`, `DONE_MODE + TRENDING` (lock gains, don't give back)

---

### SHADOW TRACKING — N11 + N12 also in Track 1

N11 and N12 appear as shadow strategies in Track 1 (testnet deployment). Their virtual P&L is tracked and displayed in the UI alongside the live V22 engine output.

---

## Decision Matrix — Adaptive System (Track 2)

Based on Phase 2 results, the following decision matrix is hardcoded in `StrategySelector`:

```
Goal State    Regime       Strategy    Rationale
─────────────────────────────────────────────────────────────────────────────
LOSS_MODE     any          N12         Max protection — streak=3, DD=19.5
CHASE_MODE    TRENDING     N03         Press momentum — Score=19.54
CHASE_MODE    NORMAL       N03         Still above average trend
CHASE_MODE    VOLATILE     V12         High WR (81.2%) with momentum
CHASE_MODE    CHOPPY       N11         Protect gains, wait for direction
CRUISE_MODE   TRENDING     V12         Ride trend conservatively
CRUISE_MODE   NORMAL       V22         Deployed baseline
CRUISE_MODE   VOLATILE     N11         Reduce exposure
CRUISE_MODE   CHOPPY       N11         Only trade golden window
DONE_MODE     any          N12         Lock in gains — lowest DD profile
```

---

## Key Findings and Decisions

### 1. Range filters are dead weight on BTC
The 20-bar Donchian width is structurally always >20pip on BTC. N01 and N02 produce identical trade logs. Any variant with a range filter ≤20pip is equivalent to no filter. This eliminates V14, V15, V16, N02, N06's range requirement, etc. All such filters removed from BTC strategy consideration.

### 2. 3-week window is insufficient for ranking
Phase 1 (Nov 17–Dec 7) coincided with a sustained BTC bull run. WR came in 87–89%, which is ~7–8 points higher than the 60-day average. The Phase 1 ranking is directionally correct (N03 was #1 in both) but cannot be used for absolute DD or Rs/day estimates.

### 3. V12 is the hidden gem
V12 (`dyn3-20-40`) scored #2 overall despite not being a "new" variant. Its cooldown structure (very short on wins, very long on losses) achieves the highest WR (81.2%) of all 26 variants while keeping MaxDD under Rs 54. It was originally classified SAFE in the catalogue; on 60-day data it's effectively a low-DD AGGRESSIVE.

### 4. N03 dominates — but requires risk management
N03's 5,685 trades/60 days means ~95 entries per day on average. In a live environment, this requires careful position sizing. At 1 contract per trade the numbers hold; scaling to multiple contracts requires the ContractSizer component (Track 2, Phase 5) to be in place first.

### 5. Session filtering is the strongest lever
The clearest pattern across all variants: session-filtered strategies have better WR and lower streak than 24h variants. The golden window (14:00–17:00 UTC) is the highest-WR 3-hour block across all data. NY session (13:00–21:00 UTC) is the best full-session window.

### 6. V22 benchmark
V22 scores as MEDIUM in the Phase 2 rerun (more data, more variation). Its high placement (#3 overall by risk score) with the lowest MaxDD in the top-6 (Rs 20.1) confirms it was the right choice for initial live deployment.

---

## V22 Uplift Comparison

How much better are the top-6 vs the currently deployed V22?

| Strategy | Rs/day | vs V22 | MaxDD |
|----------|--------|--------|-------|
| N03 all/boom/dyn3 | +1697 | +770% | 86.9 |
| V12 all/dyn3-20-40 | +695 | +256% | 53.9 |
| V22 ny/dyn5-15-30 ★ | +195 | baseline | 20.1 |
| N01 all/dyn3-10-20 | +901 | +362% | 96.5 |
| N10 no-dead/dyn | +518 | +166% | 66.8 |
| V13 all/dyn3-15 | +829 | +325% | 107.3 |

V22 is the safety anchor; the adaptive system goal is to use the aggressive slots when conditions allow and fall back to V22/N11/N12 when they don't.

---

## Files

| File | Description |
|------|-------------|
| `analysis/btc_3week_multivariant.py` | Phase 1 script — 17 variants on 3-week window |
| `analysis/btc_60day_all_variants.py` | Phase 2 script — 26 variants on 60-day window |
| `analysis/btc_dec9_backtest.py` | Dec 9-10 spot check — 15 D-variants, intraday validation |
| `analysis/VARIANTS_CATALOGUE.md` | Full variant registry with classification |
| `analysis/cache/BTCUSD_5m_*.json` | Raw bar cache (do not commit) |

---

*Date: 2026-12-10*  
*Branch: feat/delta-exchange*  
*All figures at 1 contract (0.001 BTC). Scale linearly up to position limits.*
