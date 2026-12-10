# BTC OCO Bot — Advanced Multi-Variant Adaptive System Plan

**Instrument:** BTCUSD Perpetual, Delta Exchange India  
**Strategy:** OCO dual-stop breakout on 5m candle closes  
**Objective:** Maximise daily profit while protecting capital — automatically, without manual switching  
**Prerequisite:** `BTC_DELTA_PLAN.md` Phase 4B (candle-close SL) must be complete before anything here.

---

## The Idea

The single-variant bot (V22, currently deployed) earns Rs 224/day on average. It misses large potential:
- Dec 9 showed Rs 1,190 was possible (all-hours, dynamic cooldown) vs Rs 289 captured (target session only)
- A trending day deserves more trades + more contracts; a choppy day deserves fewer
- When we're in drawdown, we should protect remaining capital automatically
- Paper and live should not need manual switching — performance gates it

The solution is a **meta-layer** that sits above the individual strategy variants.
It monitors three live signals — daily P&L, market regime, and execution streak — and
continuously selects the best-fit variant + contract size for the current moment.
Nothing is changed manually. The bot decides.

The 22 tested variants (V01–V22) plus the Dec 9-10 spot-check variants (D01–D15) give
us a known universe. 20 new proposed variants (N01–N20) extend that universe.
Before wiring up the selector, we must run all variants on 3+ weeks of real data
to know which ones are genuinely robust — not just lucky on a single trending day.

---

## System Layers

```
┌──────────────────────────────────────────────────────────────────────┐
│  LAYER 1 — GOAL TRACKER                                              │
│                                                                       │
│  Tracks daily P&L in real-time (resets at midnight UTC).             │
│  Outputs one of four goal states:                                    │
│                                                                       │
│    LOSS_MODE    daily PnL < −Rs 200    → force SAFE tier             │
│    CHASE_MODE   −Rs 200 ≤ PnL < Rs 500 → use AGGRESSIVE tier        │
│    CRUISE_MODE  Rs 500 ≤ PnL < Rs 1000 → use MEDIUM tier            │
│    DONE_MODE    PnL ≥ Rs 1000           → use SAFE tier (lock gains) │
│                                                                       │
│  State changes take effect at the next bar close (never mid-trade).  │
└─────────────────────────────┬────────────────────────────────────────┘
                              │
┌─────────────────────────────▼────────────────────────────────────────┐
│  LAYER 2 — REGIME DETECTOR                                           │
│                                                                       │
│  Reads the last 6 completed 5m bars (30 min window).                 │
│  Classifies market state once per bar close:                         │
│                                                                       │
│    TRENDING   net move > 150pip in 6 bars      → unlocks AGGRESSIVE  │
│    VOLATILE   avg bar range > 60pip             → cap at MEDIUM      │
│    CHOPPY     avg bar range < 25pip             → force SAFE         │
│    NORMAL     everything else                   → follow Layer 1     │
│                                                                       │
│  Regime overrides goal state only downward (never upgrades).        │
│  Choppy forces SAFE even if goal says CHASE.                        │
└─────────────────────────────┬────────────────────────────────────────┘
                              │
┌─────────────────────────────▼────────────────────────────────────────┐
│  LAYER 3 — STRATEGY SELECTOR                                         │
│                                                                       │
│  Cross-references goal state + regime → picks the active variant.   │
│                                                                       │
│  Decision matrix:                                                    │
│                      TRENDING   VOLATILE  CHOPPY   NORMAL            │
│    LOSS_MODE    →    SAFE       SAFE      SAFE     SAFE              │
│    CHASE_MODE   →    AGGR       MEDIUM    SAFE     AGGR              │
│    CRUISE_MODE  →    MEDIUM     MEDIUM    SAFE     MEDIUM            │
│    DONE_MODE    →    SAFE       SAFE      SAFE     SAFE              │
│                                                                       │
│  Slot assignments (filled after backtesting — TBD):                 │
│    AGGRESSIVE slot → best variant from N01–N05 or V07/V13           │
│    MEDIUM slot     → best variant from N06–N10 or V11               │
│    SAFE slot       → V22 (anchor) or D08 (target session)           │
│                                                                       │
│  Active variant is a live config value — changeable via API.        │
└─────────────────────────────┬────────────────────────────────────────┘
                              │
┌─────────────────────────────▼────────────────────────────────────────┐
│  LAYER 4 — CONTRACT SIZER                                            │
│                                                                       │
│  Applied on top of the active variant's output. Never overrides     │
│  SAFE or LOSS_MODE (always 1 contract in those states).             │
│                                                                       │
│    win streak 0–2  → 1 contract   (base)                            │
│    win streak 3–4  → 2 contracts  (press winners)                   │
│    win streak 5+   → 3 contracts  (maximum — hard cap)              │
│    loss streak 2+  → 1 contract   (always reset)                    │
│    LOSS_MODE       → 1 contract   (regardless of streak)            │
│                                                                       │
│  Streak is per-day: resets at midnight UTC with the P&L counter.    │
└─────────────────────────────┬────────────────────────────────────────┘
                              │
┌─────────────────────────────▼────────────────────────────────────────┐
│  LAYER 5 — PAPER ↔ LIVE SWITCHER                                     │
│                                                                       │
│  Automates mode promotion and demotion based on live performance.    │
│                                                                       │
│  PAPER → LIVE gate (all three must be true):                        │
│    • Paper WR ≥ 65% over last 20 trades                             │
│    • Daily P&L positive for 3 consecutive calendar days             │
│    • Current state is NOT LOSS_MODE                                  │
│                                                                       │
│  LIVE → PAPER trigger (any one):                                    │
│    • Live WR < 50% over last 10 live trades                         │
│    • Single-day loss > Rs 300                                        │
│    • Manual override via API: PATCH /api/config {"mode": "paper"}   │
│                                                                       │
│  On demotion: flattens any open live position first, then switches.  │
│  On promotion: starts with 1 contract, requires manual bump to >1.  │
└──────────────────────────────────────────────────────────────────────┘
```

---

## Session Schedule (continuous operation)

The bot runs 24/7. Each time window biases toward a tier — the selector still decides:

```
00:00–07:00 UTC  (05:30–12:30 IST)  Asian             SAFE or skip   (low volatility)
07:00–13:00 UTC  (12:30–18:30 IST)  European morning  MEDIUM         (avoid 10-13 dead zone)
13:00–17:00 UTC  (18:30–22:30 IST)  NY open + overlap AGGRESSIVE     (golden hours)
17:00–21:00 UTC  (22:30–02:30 IST)  Late NY           MEDIUM
21:00–00:00 UTC  (02:30–05:30 IST)  Post-NY           SAFE or skip
```

The 7:30 PM – midnight IST window (14:00–18:30 UTC) is always ON — it is the
anchor session proven in backtest. All other sessions are gated by regime + goal state.

---

## Phase Plan

### Summary

```
Total phases:    10
Analysis phases:  3  (P1, P2, P8)
Coding phases:    6  (P0, P3, P4, P5, P6, P7)
Live/trade phase: 1  (P9)
```

---

### Phase 0 — Candle-Close SL + Trail  [CODING]  ← DO FIRST

**Files:** `trader/engine.py`  
**Ref:** `BTC_DELTA_PLAN.md` Phase 4B — full implementation documented there.

This is a prerequisite for everything. All subsequent backtest and live work
uses candle-close SL logic. Any phase that runs live code runs Phase 4B code.

**To-Do:**
- [ ] Remove per-tick `_manage()` call from tick loop
- [ ] Add `_emergency_check()` (fires only at 2× initial SL)
- [ ] Add `_candle_close_manage()` to `_on_bar_close()`
- [ ] DRY_RUN confirm: no SL/TRAIL events between bar closes
- [ ] DRY_RUN confirm: emergency SL never fires in normal market

**Gate to next phase:** 24h DRY_RUN with zero anomalous mid-bar SL events.

---

### Phase 1 — 3-Week Multi-Variant Backtest  [ANALYSIS]

**Script:** `analysis/btc_3week_multivariant.py` (to be written)  
**Data range:** Nov 17 – Dec 7, 2026 (3 weeks, ~4,032 bars)  
**Variants to test:** N01–N15 (new proposed), plus re-run V07/V11/V13/V22 as reference anchors  

**For each variant, record:**
- Total trades, WR%, gross Rs, net Rs (after fees)
- Max drawdown (Rs), max consecutive loss streak
- Risk-adjusted score: net_Rs_per_day / maxDD (higher = better)
- Sharpe-equivalent: mean_daily_Rs / std_daily_Rs

**Deliverable:** ranked table of all variants, top 10 flagged.

**To-Do:**
- [ ] Write `analysis/btc_3week_multivariant.py` with all N01–N15 definitions
- [ ] Fetch and cache Nov 17–Dec 7 candle data from Delta prod API
- [ ] Run all variants, capture per-trade and per-day P&L
- [ ] Produce ranked output table
- [ ] Identify top 10 by risk-adjusted score

**Gate to next phase:** ≥10 variants with risk-adjusted score > V22 baseline.

---

### Phase 2 — 60-Day Deep Backtest of Top 10  [ANALYSIS]

**Script:** `analysis/btc_60day_top10.py` (to be written)  
**Data range:** Oct 8 – Dec 7, 2026 (60 days, existing cache)  
**Variants:** Top 10 from Phase 1  

**Goal:** Confirm that Phase 1 results hold over a longer period.
Any variant that looked good on 3 weeks but collapses over 60 days is rejected.

**Deliverable:** Final 5 variants assigned to slots:
- AGGRESSIVE slot: 1 variant
- MEDIUM slot: 1–2 variants (session-dependent)
- SAFE slot: V22 anchor + 1 alternative

**To-Do:**
- [ ] Run top 10 on 60-day data
- [ ] Reject any variant with 60-day MaxDD > 2× its 3-week MaxDD
- [ ] Reject any variant with 60-day WR < 60% (too fragile over longer period)
- [ ] Assign final slot assignments

**Gate to next phase:** 5 slot-assigned variants confirmed.

---

### Phase 3 — Goal Tracker (Layer 1)  [CODING]

**File:** `trader/goal_tracker.py` (new file)  
**Integration:** called from `engine.py` after every trade close and at midnight reset

**Interface:**
```python
class GoalTracker:
    def record_trade(self, pnl_rs: float) -> None: ...
    def reset_day(self) -> None: ...          # called at midnight UTC
    @property
    def state(self) -> str: ...               # LOSS_MODE / CHASE_MODE / CRUISE_MODE / DONE_MODE
    @property
    def daily_pnl(self) -> float: ...
```

**Thresholds (configurable via env var):**
```
GOAL_LOSS_THRESHOLD   = -200    # Rs — triggers LOSS_MODE
GOAL_DAILY_TARGET     = 500     # Rs — switches CHASE → CRUISE
GOAL_DONE_THRESHOLD   = 1000    # Rs — switches to DONE_MODE
```

**To-Do:**
- [ ] Write `trader/goal_tracker.py` with state machine
- [ ] Persist daily_pnl to SQLite (survives restarts)
- [ ] Expose `goal_state` and `daily_pnl` via `/api/status`
- [ ] Wire into `engine.py`: after `_close_trade()`, call `goal_tracker.record_trade()`
- [ ] Add midnight reset cron inside the engine's bar-close loop
- [ ] Unit test: verify all state transitions with synthetic P&L sequences

---

### Phase 4 — Regime Detector (Layer 2)  [CODING]

**File:** `trader/regime_detector.py` (new file)  
**Integration:** called from `engine.py` inside `_on_bar_close()`

**Interface:**
```python
class RegimeDetector:
    def update(self, bar_high: float, bar_low: float, bar_close: float) -> None: ...
    @property
    def regime(self) -> str: ...    # TRENDING / VOLATILE / CHOPPY / NORMAL
```

**Algorithm:**
```
net_move    = abs(close_now - close_6_bars_ago)
avg_range   = mean(bar_high[i] - bar_low[i] for i in last 6 bars)

if net_move > 150 * PIP:            → TRENDING
elif avg_range > 60 * PIP:          → VOLATILE
elif avg_range < 25 * PIP:          → CHOPPY
else:                               → NORMAL
```

**To-Do:**
- [ ] Write `trader/regime_detector.py` with rolling 6-bar window
- [ ] Expose `regime` via `/api/status`
- [ ] Backtest-verify: check that TRENDING correctly identified Dec 9 bull run
- [ ] Unit test: boundary values for all four regimes

---

### Phase 5 — Strategy Selector (Layer 3)  [CODING]

**Files:** `trader/strategy_selector.py` (new), `trader/config.py` (extend), `trader/engine.py` (integrate)

**Concept:** The engine currently uses hardcoded params from `cfg`. After Phase 5,
it reads `active_variant` from a live config object that the selector updates
at every bar close.

**Interface:**
```python
class StrategySelector:
    def __init__(self, goal_tracker, regime_detector, variant_registry): ...
    def update(self) -> VariantConfig: ...   # call at bar close, returns active config
```

**Variant registry:** A dict of `VariantConfig` objects, keyed by name:
```python
VARIANTS = {
    "AGGRESSIVE": VariantConfig(session=sess_ny, cooldown_win=3, cooldown_loss=10, ...),
    "MEDIUM":     VariantConfig(session=sess_active, cooldown_win=5, cooldown_loss=15, ...),
    "SAFE":       VariantConfig(session=sess_target, cooldown_win=5, cooldown_loss=15, ...),
}
```
Actual variant params filled in after Phase 2 slot assignment.

**To-Do:**
- [ ] Define `VariantConfig` dataclass (all strategy params in one object)
- [ ] Write `trader/strategy_selector.py` with decision matrix
- [ ] Extend `trader/config.py` to hold the variant registry
- [ ] Modify `engine.py`: replace hardcoded `cfg` lookups with `selector.update()` at bar close
- [ ] Expose `active_variant` via `/api/status`
- [ ] Integration test: inject fake goal + regime states, verify correct variant selected

---

### Phase 6 — Contract Sizer (Layer 4)  [CODING]

**File:** `trader/contract_sizer.py` (new)  
**Integration:** called from `engine.py` just before `_arm_oco()`

**Interface:**
```python
class ContractSizer:
    def size(self, goal_state: str) -> int: ...    # returns contracts for next trade
    def record_win(self) -> None: ...
    def record_loss(self) -> None: ...
    def reset_day(self) -> None: ...
```

**Rules:**
```
LOSS_MODE always          → 1
win_streak >= 5           → 3  (hard cap)
win_streak >= 3           → 2
loss_streak >= 2          → 1  (reset)
else                      → 1  (base)
```

**To-Do:**
- [ ] Write `trader/contract_sizer.py`
- [ ] Persist streak to SQLite (survives restarts)
- [ ] Wire into `engine.py`: `contracts = contract_sizer.size(goal.state)`
- [ ] Wire into `_close_trade()`: call `record_win()` or `record_loss()`
- [ ] Expose `win_streak`, `loss_streak`, `contracts_next` via `/api/status`
- [ ] Unit test: streak scenarios including loss-streak reset

---

### Phase 7 — Paper ↔ Live Switcher (Layer 5)  [CODING]

**Files:** `trader/mode_switcher.py` (new), `trader/engine.py` (integrate), `api/main.py` (extend)

**Concept:** `dry_run` becomes a dynamic runtime flag, not just an env var.
The switcher evaluates promotion/demotion criteria after every trade close.

**Interface:**
```python
class ModeSwitcher:
    def evaluate(self, goal_state: str) -> None: ...  # call after each trade
    def force_paper(self) -> None: ...                 # API-triggered demotion
    @property
    def is_live(self) -> bool: ...
```

**Promotion gate (all three required):**
```
paper_wr_last_20  >= 0.65
consecutive_positive_days >= 3
goal_state != LOSS_MODE
```

**Demotion triggers (any one):**
```
live_wr_last_10  < 0.50
single_day_loss  > -Rs 300
manual API call
```

**On demotion:** call `client.flatten(pid, contracts)` before switching dry_run=True.  
**On promotion:** switch dry_run=False, reset contracts=1, log promotion event.

**To-Do:**
- [ ] Write `trader/mode_switcher.py`
- [ ] Add `POST /api/mode {"mode": "paper"|"live"}` to `api/main.py`
- [ ] Persist last-20-paper-trades WR and consecutive-day streak to SQLite
- [ ] Wire promotion/demotion into `engine.py` after `_close_trade()`
- [ ] Expose `mode`, `paper_wr_20`, `consecutive_days` via `/api/status`
- [ ] Integration test: simulate 20 paper trades → auto-promotion → demotion trigger

---

### Phase 8 — 3-Week Live Paper Validation  [ANALYSIS / VALIDATION]

**What:** Run the fully-wired adaptive engine in DRY_RUN=true for 3 live weeks.  
**Goal:** Compare actual daily P&L vs backtest predicted daily P&L for each day.

**Metrics to track (daily):**
- Goal state transitions (how many times it switched CHASE→CRUISE, etc.)
- Regime classifications (% of time in TRENDING / CHOPPY / NORMAL)
- Contracts used per trade (streak sizing working?)
- Paper WR and daily net Rs vs backtest expectation
- Paper promotion gate: does it trigger within 3 weeks?

**Pass criteria:**
- Paper WR ≥ 60% (down from 65% promotion gate — just sanity check)
- Mean daily Rs ≥ Rs 150 (conservatively below V22 60-day baseline of Rs 224)
- Zero engine crashes or orphaned state
- Regime detector correctly identified any trending days (manual spot-check)

**Gate to Phase 9:** All pass criteria met for ≥15 of the 21 live paper days.

---

### Phase 9 — Live Orders  [LIVE / TRADING]

**Gate:** Phase 8 complete + paper WR ≥ 65% over last 20 paper trades  
**Initial:** 1 contract, DELTA_ENV=prod, DRY_RUN=false  

**Scaling ladder (from BTC_DELTA_PLAN.md):**
```
contracts=1   → validation   (first 30 trades)
contracts=10  → calibration  (trades 31–130)
contracts=50  → target run   (trades 130+, WR ≥ 60%)
```

Scaling is manual via `PATCH /api/config {"contracts": N}` — the contract sizer
operates within whatever ceiling is set, not beyond it.

---

## To-Do Summary (all phases)

### Analysis
- [ ] P1: Write 3-week multi-variant backtest script (`btc_3week_multivariant.py`)
- [ ] P1: Fetch and cache Nov 17–Dec 7 data
- [ ] P1: Rank N01–N15, identify top 10
- [ ] P2: Run top 10 on 60-day data, assign slot variants
- [ ] P8: 3-week live paper run, track daily metrics

### Coding
- [ ] P0: `engine.py` — candle-close SL (Phase 4B in BTC_DELTA_PLAN.md)
- [ ] P3: `trader/goal_tracker.py` — state machine + DB persistence
- [ ] P4: `trader/regime_detector.py` — 6-bar rolling window classifier
- [ ] P5: `trader/strategy_selector.py` — decision matrix + variant registry
- [ ] P5: `trader/config.py` — extend with VariantConfig + registry
- [ ] P5: `engine.py` — replace hardcoded cfg with selector.update()
- [ ] P6: `trader/contract_sizer.py` — streak-based sizing
- [ ] P7: `trader/mode_switcher.py` — paper↔live gate logic
- [ ] P7: `api/main.py` — POST /api/mode endpoint
- [ ] All: Extend `/api/status` with new fields (goal_state, regime, active_variant, contracts_next, mode)

### Infrastructure
- [ ] DB migration: add `daily_pnl`, `goal_state`, `regime`, `mode`, `win_streak`, `loss_streak` columns
- [ ] `docker-compose.yml`: add new env vars for goal thresholds (GOAL_LOSS_THRESHOLD, etc.)

---

## File Structure After All Phases

```
trader/
  engine.py              — modified: integrate all layers
  config.py              — extended: VariantConfig, variant registry, goal thresholds
  goal_tracker.py        — NEW: Layer 1
  regime_detector.py     — NEW: Layer 2
  strategy_selector.py   — NEW: Layer 3
  contract_sizer.py      — NEW: Layer 4
  mode_switcher.py       — NEW: Layer 5
  delta_client.py        — unchanged
  delta_ws.py            — unchanged
  db.py                  — extended: new columns
  main.py                — unchanged

analysis/
  btc_3week_multivariant.py    — NEW: Phase 1 backtest
  btc_60day_top10.py           — NEW: Phase 2 backtest
  btc_dec9_backtest.py         — existing
  VARIANTS_CATALOGUE.md        — updated after Phase 1 + 2
```

---

## Security Constraints (carry-forward, non-negotiable)

1. Never commit `.env` — API keys in Coolify env vars only
2. `contracts` ≤ 10 until 50+ live trades validated
3. Always leave account flat — `scripts/delta_flatten.py` if interrupted
4. `DRY_RUN=true` for every first run in a new environment
5. `DELTA_API_KEY` / `DELTA_API_SECRET` never in repo
6. Mode promotion never bypasses the flat-then-switch sequence

---

*Plan created: 2026-12-10*  
*Basis: 60-day + Dec 9-10 backtest on real Delta prod data, candle-close SL architecture*  
*Current deployed strategy: V22 (Phase 4 engine). Phase 4B is prerequisite to this plan.*
