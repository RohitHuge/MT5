# Track 2 — Advanced Delta: Adaptive Multi-Strategy Engine

**Goal:** Build a fully adaptive trading system in `/advanced-delta/` that automatically
switches between AGGRESSIVE / MEDIUM / SAFE strategies based on daily P&L goal state and
market regime. Includes live/paper auto-switching and a full comparison dashboard.

**Timeline:** 2–3 days. Runs alongside the current deployment without touching it.  
**Directory:** `E:\PROJECTS\MT5-delta\advanced-delta\`  
**Ports:** API on 3021, UI on 3020 (current runs on 3011/3010)  
**Branch:** Create `feat/advanced-delta` from `feat/delta-exchange`

---

## Architecture Summary

```
One engine. One state machine. The arm gate changes based on adaptive state.

Every bar close:
  RegimeDetector  → TRENDING / CHOPPY / VOLATILE / NORMAL
  GoalTracker     → CHASE_MODE / CRUISE_MODE / LOSS_MODE / DONE_MODE
  StrategySelector → picks active_strategy (session_fn + cooldown + boom)
  ContractSizer   → returns contracts = 1 / 2 / 3
  Engine._arm_oco → uses active_strategy to gate the OCO arm decision
  ModeSwitcher    → evaluates live/paper promotion/demotion after each trade

Five new files. ~8 lines changed in engine.py.
Core execution (SL/trail/entry) is NEVER touched.
```

## Strategy Slot Assignments (from Phase 2 60-day backtest)

```
AGGRESSIVE : N03  all/boom/dyn3        WR=80.8%  Rs/day=+1697  MaxDD=87
AGGRESSIVE2: V12  all/dyn3-20-40       WR=81.2%  Rs/day=+695   MaxDD=54
MEDIUM     : V22  ny/dyn5-15-30        WR=80.5%  Rs/day=+195   MaxDD=20
SAFE       : N11  golden/14-17UTC/dyn  WR=79.9%  Rs/day=+132   MaxDD=21
SAFE2/LOSS : N12  overlap/13-16UTC/dyn WR=78.9%  Rs/day=+115   MaxDD=20
```

## Goal State Thresholds

```
LOSS_MODE    daily_pnl < -Rs 200   → N12 (maximum protection)
CHASE_MODE   -Rs 200 ≤ pnl < Rs 500 → N03 (press for target)
CRUISE_MODE  Rs 500 ≤ pnl < Rs 1000 → V22 (hold gains)
DONE_MODE    pnl ≥ Rs 1000           → N12 (lock profits)
```

## Decision Matrix

```
                TRENDING  VOLATILE  CHOPPY   NORMAL
LOSS_MODE   →   N12       N12       N12      N12
CHASE_MODE  →   N03       V22       N11      N03
CRUISE_MODE →   V22       V22       N11      V22
DONE_MODE   →   N12       N12       N12      N12
```

---

## Phase Overview

```
Phase 0 — Directory + base copy    (~30 min)   git + file copy
Phase 1 — DB schema                (~30 min)   advanced-delta/trader/db.py
Phase 2 — GoalTracker              (~90 min)   goal_tracker.py
Phase 3 — RegimeDetector           (~60 min)   regime_detector.py
Phase 4 — StrategySelector         (~60 min)   strategy_selector.py + variant_config.py
Phase 5 — ContractSizer            (~45 min)   contract_sizer.py
Phase 6 — ModeSwitcher             (~90 min)   mode_switcher.py
Phase 7 — Engine integration       (~60 min)   engine.py (hook all 5 components)
Phase 8 — API extensions           (~60 min)   api/main.py
Phase 9 — UI advanced dashboard    (~120 min)  ui/src/
Phase 10 — Docker + deploy         (~30 min)   docker-compose.yml + Coolify
```

**Total: ~11 hours of focused work (2 days at comfortable pace).**

---

## Phase 0 — Directory Setup

### Task 0.1 — Create branch

```bash
git checkout feat/delta-exchange
git checkout -b feat/advanced-delta
```

### Task 0.2 — Create directory structure

```bash
mkdir -p advanced-delta/trader
mkdir -p advanced-delta/api
mkdir -p advanced-delta/ui/src
mkdir -p advanced-delta/ui/public
```

### Task 0.3 — Copy existing code as base

Copy these files verbatim (they are the starting point, not modified in place):
```
trader/engine.py          → advanced-delta/trader/engine.py
trader/config.py          → advanced-delta/trader/config.py
trader/db.py              → advanced-delta/trader/db.py
trader/delta_client.py    → advanced-delta/trader/delta_client.py
trader/delta_ws.py        → advanced-delta/trader/delta_ws.py
trader/main.py            → advanced-delta/trader/main.py
trader/shadow_tracker.py  → advanced-delta/trader/shadow_tracker.py  (from Track 1)
api/main.py               → advanced-delta/api/main.py
api/db.py                 → advanced-delta/api/db.py
api/models.py             → advanced-delta/api/models.py
ui/src/                   → advanced-delta/ui/src/  (full copy)
ui/public/                → advanced-delta/ui/public/ (full copy)
ui/Dockerfile             → advanced-delta/ui/Dockerfile
ui/nginx.conf             → advanced-delta/ui/nginx.conf
ui/package.json           → advanced-delta/ui/package.json
trader/Dockerfile         → advanced-delta/trader/Dockerfile
api/Dockerfile            → advanced-delta/api/Dockerfile
api/requirements.txt      → advanced-delta/api/requirements.txt
trader/requirements.txt   → advanced-delta/trader/requirements.txt (if exists)
```

### Task 0.4 — Create docker-compose.yml for advanced-delta

Create `advanced-delta/docker-compose.yml`:
```yaml
services:
  trader:
    build: ./trader
    restart: always
    environment:
      - DELTA_ENV=${DELTA_ENV}
      - DELTA_API_KEY=${DELTA_API_KEY}
      - DELTA_API_SECRET=${DELTA_API_SECRET}
      - DELTA_SYMBOL=${DELTA_SYMBOL:-BTCUSD}
      - DB_PATH=/data/adv_oco.db
      - DRY_RUN=${DRY_RUN:-true}
      - AUTO_START=${AUTO_START:-false}
      - LOG_LEVEL=${LOG_LEVEL:-INFO}
      - GOAL_LOSS_THRESHOLD=${GOAL_LOSS_THRESHOLD:--200}
      - GOAL_DAILY_TARGET=${GOAL_DAILY_TARGET:-500}
      - GOAL_DONE_THRESHOLD=${GOAL_DONE_THRESHOLD:-1000}
      - PAPER_WR_GATE=${PAPER_WR_GATE:-0.65}
      - PAPER_DAYS_GATE=${PAPER_DAYS_GATE:-3}
    volumes:
      - adv_delta_data:/data
    networks:
      - adv_internal

  api:
    build: ./api
    restart: always
    environment:
      - DB_PATH=/data/adv_oco.db
      - LOG_LEVEL=${LOG_LEVEL:-INFO}
    volumes:
      - adv_delta_data:/data
    ports:
      - "${API_PORT:-3021}:8000"
    networks:
      - adv_internal
    depends_on:
      - trader

  ui:
    build: ./ui
    restart: always
    ports:
      - "${UI_PORT:-3020}:80"
    networks:
      - adv_internal
    depends_on:
      - api

volumes:
  adv_delta_data:

networks:
  adv_internal:
```

---

## Phase 1 — DB Schema Extension

**File: `advanced-delta/trader/db.py`**

### Task 1.1 — Add `daily_goal` table to `init_db()`

```sql
CREATE TABLE IF NOT EXISTS daily_goal (
    date        TEXT PRIMARY KEY,   -- YYYY-MM-DD UTC
    goal_state  TEXT,               -- CHASE_MODE / CRUISE_MODE / LOSS_MODE / DONE_MODE
    daily_pnl_rs REAL DEFAULT 0,
    updated_at  TEXT
)
```

### Task 1.2 — Add `mode_history` table to `init_db()`

```sql
CREATE TABLE IF NOT EXISTS mode_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event       TEXT,    -- PROMOTED_TO_LIVE / DEMOTED_TO_PAPER / MANUAL_PAPER
    reason      TEXT,
    paper_wr    REAL,
    live_wr     REAL,
    daily_pnl_rs REAL,
    occurred_at TEXT
)
```

### Task 1.3 — Add `regime_log` table to `init_db()`

```sql
CREATE TABLE IF NOT EXISTS regime_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    regime      TEXT,    -- TRENDING / VOLATILE / CHOPPY / NORMAL
    net_move_pip REAL,
    avg_range_pip REAL,
    logged_at   TEXT
)
```

### Task 1.4 — Add helper functions

```python
def get_today_pnl_rs(conn) -> float:
    """Sum of net_pnl_rs for all trades closed today (UTC date)."""
    row = conn.execute(
        "SELECT COALESCE(SUM(net_pnl * ?), 0) FROM trades WHERE date(closed_at)=date('now')",
        (85.7,)   # INR_RATE — import from config if available
    ).fetchone()
    return float(row[0])

def save_goal_state(conn, date_str: str, state: str, pnl_rs: float) -> None:
    conn.execute(
        """INSERT INTO daily_goal (date, goal_state, daily_pnl_rs, updated_at)
           VALUES (?,?,?,datetime('now'))
           ON CONFLICT(date) DO UPDATE SET
             goal_state=excluded.goal_state,
             daily_pnl_rs=excluded.daily_pnl_rs,
             updated_at=excluded.updated_at""",
        (date_str, state, pnl_rs)
    )
    conn.commit()

def insert_mode_event(conn, event: str, reason: str, paper_wr: float,
                      live_wr: float, daily_pnl_rs: float) -> None:
    conn.execute(
        """INSERT INTO mode_history
           (event, reason, paper_wr, live_wr, daily_pnl_rs, occurred_at)
           VALUES (?,?,?,?,?,datetime('now'))""",
        (event, reason, paper_wr, live_wr, daily_pnl_rs)
    )
    conn.commit()
```

---

## Phase 2 — GoalTracker

**File: `advanced-delta/trader/goal_tracker.py`** — create from scratch.

### Task 2.1 — Class definition

```python
"""
GoalTracker — monitors daily P&L and outputs one of four goal states.

States:
  LOSS_MODE    daily_pnl_rs < LOSS_THRESHOLD      (default: -200)
  CHASE_MODE   LOSS_THRESHOLD <= pnl < DAILY_TARGET (default: 500)
  CRUISE_MODE  DAILY_TARGET <= pnl < DONE_THRESHOLD (default: 1000)
  DONE_MODE    pnl >= DONE_THRESHOLD

Resets at midnight UTC. Persists state to DB (survives container restart).
State changes only take effect at bar close (never mid-trade).
"""
import os
import logging
from datetime import datetime, timezone

log = logging.getLogger("delta.goal")

LOSS_THRESHOLD  = float(os.getenv("GOAL_LOSS_THRESHOLD", "-200"))
DAILY_TARGET    = float(os.getenv("GOAL_DAILY_TARGET",   "500"))
DONE_THRESHOLD  = float(os.getenv("GOAL_DONE_THRESHOLD", "1000"))
```

### Task 2.2 — GoalTracker class

```python
class GoalTracker:
    def __init__(self, conn):
        self._conn       = conn
        self._state      = "CHASE_MODE"
        self._daily_pnl  = 0.0          # Rs
        self._today      = ""           # YYYY-MM-DD UTC
        self._refresh()                 # load from DB on startup

    def _refresh(self) -> None:
        """Load today's accumulated P&L from trades table."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != self._today:
            self._today     = today
            self._daily_pnl = 0.0       # day rolled over — reset
        self._daily_pnl = get_today_pnl_rs(self._conn)
        self._state     = self._compute_state(self._daily_pnl)

    def _compute_state(self, pnl_rs: float) -> str:
        if pnl_rs < LOSS_THRESHOLD:   return "LOSS_MODE"
        if pnl_rs >= DONE_THRESHOLD:  return "DONE_MODE"
        if pnl_rs >= DAILY_TARGET:    return "CRUISE_MODE"
        return "CHASE_MODE"

    def on_bar_close(self) -> None:
        """Call at every bar close to refresh state."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != self._today:
            log.info("GoalTracker: new day — resetting daily P&L")
            self._today     = today
            self._daily_pnl = 0.0
        self._daily_pnl = get_today_pnl_rs(self._conn)
        new_state = self._compute_state(self._daily_pnl)
        if new_state != self._state:
            log.info("GoalTracker: %s → %s  (pnl=Rs%.0f)", self._state, new_state, self._daily_pnl)
        self._state = new_state
        save_goal_state(self._conn, self._today, self._state, self._daily_pnl)

    @property
    def state(self) -> str:
        return self._state

    @property
    def daily_pnl_rs(self) -> float:
        return self._daily_pnl
```

### Task 2.3 — Import `get_today_pnl_rs` and `save_goal_state`

At top of `goal_tracker.py`:
```python
from db import get_today_pnl_rs, save_goal_state
```

### Task 2.4 — Unit test (manual verification)

Add a `__main__` block at bottom:
```python
if __name__ == "__main__":
    import sqlite3
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    # Create minimal trades table
    conn.execute("CREATE TABLE trades (net_pnl REAL, closed_at TEXT)")
    conn.execute("INSERT INTO trades VALUES (5.0, datetime('now'))")
    conn.execute("INSERT INTO trades VALUES (-2.0, datetime('now'))")
    conn.commit()
    gt = GoalTracker(conn)
    print(f"state={gt.state}  pnl=Rs{gt.daily_pnl_rs:.1f}")
    # Expected: state=CHASE_MODE (5-2)*86 = Rs 258 which is in CHASE range
```

---

## Phase 3 — RegimeDetector

**File: `advanced-delta/trader/regime_detector.py`** — create from scratch.

### Task 3.1 — Class definition

```python
"""
RegimeDetector — classifies market regime from last 6 completed 5m bars.

Regimes:
  TRENDING   abs(close_now - close_6_bars_ago) > 150 pip    → unlock aggressive
  VOLATILE   avg(bar_high - bar_low) > 60 pip               → cap at medium
  CHOPPY     avg(bar_high - bar_low) < 25 pip               → force safe
  NORMAL     everything else                                 → follow goal state

Regime can only downgrade goal tier (CHOPPY forces SAFE even in CHASE_MODE).
Regime cannot upgrade (TRENDING does not force AGGRESSIVE in LOSS_MODE).
"""
from collections import deque
import logging

log = logging.getLogger("delta.regime")

PIP              = 0.50
TREND_PIP_THRESHOLD   = 150   # pip net move in 6 bars
VOLATILE_PIP_THRESHOLD = 60   # pip avg range
CHOPPY_PIP_THRESHOLD  = 25    # pip avg range
WINDOW_BARS      = 6
```

### Task 3.2 — RegimeDetector class

```python
class RegimeDetector:
    def __init__(self):
        # Stores (high, low, close) tuples for last WINDOW_BARS bars
        self._bars: deque[tuple[float, float, float]] = deque(maxlen=WINDOW_BARS + 1)
        self._regime = "NORMAL"

    def update(self, bar_high: float, bar_low: float, bar_close: float) -> None:
        """Call at every bar close with the completed candle's H/L/C."""
        self._bars.append((bar_high, bar_low, bar_close))
        if len(self._bars) < WINDOW_BARS:
            return   # not enough data yet

        highs  = [b[0] for b in self._bars]
        lows   = [b[1] for b in self._bars]
        closes = [b[2] for b in self._bars]

        avg_range = sum(h - l for h, l in zip(highs, lows)) / len(highs) / PIP
        net_move  = abs(closes[-1] - closes[0]) / PIP

        old = self._regime
        if net_move > TREND_PIP_THRESHOLD:
            self._regime = "TRENDING"
        elif avg_range > VOLATILE_PIP_THRESHOLD:
            self._regime = "VOLATILE"
        elif avg_range < CHOPPY_PIP_THRESHOLD:
            self._regime = "CHOPPY"
        else:
            self._regime = "NORMAL"

        if self._regime != old:
            log.info(
                "RegimeDetector: %s → %s  (net_move=%.0fpip  avg_range=%.0fpip)",
                old, self._regime, net_move, avg_range
            )

    @property
    def regime(self) -> str:
        return self._regime

    @property
    def debug_info(self) -> dict:
        """For API exposure."""
        if not self._bars:
            return {"regime": self._regime, "net_move_pip": 0, "avg_range_pip": 0}
        highs  = [b[0] for b in self._bars]
        lows   = [b[1] for b in self._bars]
        closes = [b[2] for b in self._bars]
        return {
            "regime":        self._regime,
            "net_move_pip":  round(abs(closes[-1] - closes[0]) / PIP, 1) if len(closes)>1 else 0,
            "avg_range_pip": round(sum(h-l for h,l in zip(highs,lows))/len(highs)/PIP, 1) if highs else 0,
        }
```

---

## Phase 4 — StrategySelector + VariantConfig

### Task 4.1 — Create `advanced-delta/trader/variant_config.py`

```python
"""
VariantConfig — dataclass that holds everything the engine needs to arm an OCO.
One VariantConfig instance per strategy. Swapped at bar close by StrategySelector.
"""
from dataclasses import dataclass, field
from typing import Callable, Optional
from datetime import datetime

@dataclass
class VariantConfig:
    name:          str
    session_fn:    Callable[[datetime], bool]
    cd_win:        int        # bars cooldown after a win
    cd_loss:       int        # bars cooldown after a loss
    cd_streak:     int        # bars cooldown when streak >= 3
    boom_fn:       Optional[Callable] = None   # None = no boom override

    def cooldown(self, streak: int) -> int:
        if streak >= 3: return self.cd_streak
        if streak > 0:  return self.cd_loss
        return self.cd_win
```

### Task 4.2 — Create `advanced-delta/trader/strategy_selector.py`

```python
"""
StrategySelector — cross-references GoalTracker state + RegimeDetector regime
to select the active VariantConfig.

Decision matrix:
                TRENDING  VOLATILE  CHOPPY   NORMAL
LOSS_MODE   →   N12       N12       N12      N12      (maximum protection)
CHASE_MODE  →   N03       V22       N11      N03      (press for target)
CRUISE_MODE →   V22       V22       N11      V22      (hold gains safely)
DONE_MODE   →   N12       N12       N12      N12      (lock profits)
"""
import logging
from datetime import datetime, timezone
from variant_config import VariantConfig

log = logging.getLogger("delta.selector")

PIP = 0.50

# ── Session functions ────────────────────────────────────────────────────────

def sess_all(dt: datetime) -> bool:     return True
def sess_ny(dt: datetime) -> bool:      return 13 <= dt.hour < 21
def sess_golden(dt: datetime) -> bool:  return 14 <= dt.hour < 17
def sess_overlap(dt: datetime) -> bool: return 13 <= dt.hour < 16
def sess_v22(dt: datetime) -> bool:     return (13 <= dt.hour < 21) and dt.weekday() != 5

# ── Boom override ─────────────────────────────────────────────────────────────

def boom_fn(bar_history) -> bool:
    """Returns True if last 3 bars moved > 150pip net (momentum burst)."""
    if len(bar_history) < 3:
        return False
    closes = [h for h, _ in list(bar_history)[-3:]]   # bar_history stores (high, low)
    # Use high-low midpoints as close proxy
    mids = [(h + l) / 2 for h, l in list(bar_history)[-3:]]
    return abs(mids[-1] - mids[0]) > 150 * PIP

# ── Variant registry ───────────────────────────────────────────────────────────

VARIANTS = {
    "N03": VariantConfig(
        name="N03", session_fn=sess_all,
        cd_win=3, cd_loss=10, cd_streak=20,
        boom_fn=boom_fn,
    ),
    "V22": VariantConfig(
        name="V22", session_fn=sess_v22,
        cd_win=5, cd_loss=15, cd_streak=30,
        boom_fn=None,
    ),
    "N11": VariantConfig(
        name="N11", session_fn=sess_golden,
        cd_win=5, cd_loss=15, cd_streak=30,
        boom_fn=None,
    ),
    "N12": VariantConfig(
        name="N12", session_fn=sess_overlap,
        cd_win=5, cd_loss=15, cd_streak=30,
        boom_fn=None,
    ),
}

# ── Decision matrix ────────────────────────────────────────────────────────────

MATRIX = {
    ("LOSS_MODE",   "TRENDING"):  "N12",
    ("LOSS_MODE",   "VOLATILE"):  "N12",
    ("LOSS_MODE",   "CHOPPY"):    "N12",
    ("LOSS_MODE",   "NORMAL"):    "N12",
    ("CHASE_MODE",  "TRENDING"):  "N03",
    ("CHASE_MODE",  "VOLATILE"):  "V22",
    ("CHASE_MODE",  "CHOPPY"):    "N11",
    ("CHASE_MODE",  "NORMAL"):    "N03",
    ("CRUISE_MODE", "TRENDING"):  "V22",
    ("CRUISE_MODE", "VOLATILE"):  "V22",
    ("CRUISE_MODE", "CHOPPY"):    "N11",
    ("CRUISE_MODE", "NORMAL"):    "V22",
    ("DONE_MODE",   "TRENDING"):  "N12",
    ("DONE_MODE",   "VOLATILE"):  "N12",
    ("DONE_MODE",   "CHOPPY"):    "N12",
    ("DONE_MODE",   "NORMAL"):    "N12",
}


class StrategySelector:
    def __init__(self):
        self._active_name   = "V22"     # default on startup
        self._active        = VARIANTS["V22"]

    def select(self, goal_state: str, regime: str) -> VariantConfig:
        """Call at bar close. Returns active VariantConfig."""
        key  = (goal_state, regime)
        name = MATRIX.get(key, "V22")
        v    = VARIANTS.get(name, VARIANTS["V22"])
        if name != self._active_name:
            log.info(
                "StrategySelector: %s → %s  (goal=%s regime=%s)",
                self._active_name, name, goal_state, regime,
            )
            self._active_name = name
            self._active      = v
        return v

    @property
    def active_name(self) -> str:
        return self._active_name

    @property
    def active(self) -> VariantConfig:
        return self._active
```

---

## Phase 5 — ContractSizer

**File: `advanced-delta/trader/contract_sizer.py`** — create from scratch.

### Task 5.1 — Class definition

```python
"""
ContractSizer — returns contract count based on win streak and goal state.

Rules:
  LOSS_MODE always          → 1  (regardless of streak)
  win_streak >= 5           → 3  (hard cap)
  win_streak >= 3           → 2
  loss_streak >= 2          → reset to 1 (stop pressing)
  else                      → 1  (base)

Streak resets at midnight UTC with daily P&L.
"""
import logging

log = logging.getLogger("delta.sizer")

MAX_CONTRACTS = 3


class ContractSizer:
    def __init__(self):
        self._win_streak  = 0
        self._loss_streak = 0

    def size(self, goal_state: str) -> int:
        """Returns contract count for the NEXT trade."""
        if goal_state == "LOSS_MODE":
            return 1
        if self._loss_streak >= 2:
            return 1
        if self._win_streak >= 5:
            return MAX_CONTRACTS
        if self._win_streak >= 3:
            return 2
        return 1

    def record_win(self) -> None:
        self._win_streak  += 1
        self._loss_streak  = 0
        log.debug("ContractSizer: win  win_streak=%d", self._win_streak)

    def record_loss(self) -> None:
        self._loss_streak += 1
        self._win_streak   = 0
        log.debug("ContractSizer: loss  loss_streak=%d", self._loss_streak)

    def reset_day(self) -> None:
        """Call at midnight UTC."""
        self._win_streak  = 0
        self._loss_streak = 0
        log.info("ContractSizer: daily reset")

    @property
    def win_streak(self) -> int:  return self._win_streak

    @property
    def loss_streak(self) -> int: return self._loss_streak
```

---

## Phase 6 — ModeSwitcher

**File: `advanced-delta/trader/mode_switcher.py`** — create from scratch.

### Task 6.1 — Class definition

```python
"""
ModeSwitcher — evaluates paper→live promotion and live→paper demotion.

Promotion gate (ALL three required):
  paper_wr_last_20 >= PAPER_WR_GATE       (default: 0.65)
  consecutive_positive_days >= 3
  goal_state != LOSS_MODE

Demotion trigger (ANY ONE):
  live_wr_last_10 < 0.50
  single_day_loss_rs > 300
  manual API call → force_paper()

On demotion: signals engine to flatten, then sets dry_run=True.
On promotion: sets dry_run=False, resets contracts=1.

IMPORTANT: mode_switcher.is_live is READ by engine._enter() to decide
whether to place real orders. It does NOT call Delta API itself.
"""
import os
import logging
from collections import deque
from datetime import datetime, timezone

log = logging.getLogger("delta.mode")

PAPER_WR_GATE     = float(os.getenv("PAPER_WR_GATE",  "0.65"))
PAPER_DAYS_GATE   = int(os.getenv("PAPER_DAYS_GATE",  "3"))
LIVE_WR_DEMOTION  = 0.50
MAX_DAILY_LOSS_RS = 300.0
```

### Task 6.2 — ModeSwitcher class

```python
class ModeSwitcher:
    def __init__(self, conn, start_live: bool = False):
        self._conn              = conn
        self._is_live           = start_live
        self._paper_trades: deque[bool] = deque(maxlen=20)  # True=win
        self._live_trades:  deque[bool] = deque(maxlen=10)
        self._positive_days     = 0
        self._last_day_pnl_rs   = 0.0
        self._flatten_requested = False   # engine reads this

    def record_trade(self, net_pnl_rs: float, goal_state: str) -> None:
        """Call after every trade close."""
        is_win = net_pnl_rs > 0
        if self._is_live:
            self._live_trades.append(is_win)
            self._check_demotion(net_pnl_rs)
        else:
            self._paper_trades.append(is_win)
            self._check_promotion(goal_state)

    def on_day_close(self, daily_pnl_rs: float, goal_state: str) -> None:
        """Call at midnight UTC."""
        if daily_pnl_rs > 0:
            self._positive_days += 1
        else:
            self._positive_days = 0
        self._last_day_pnl_rs = daily_pnl_rs
        if self._is_live:
            if daily_pnl_rs < -MAX_DAILY_LOSS_RS:
                self._demote(f"daily loss Rs{daily_pnl_rs:.0f} > threshold")

    def force_paper(self) -> None:
        """API-triggered manual demotion."""
        if self._is_live:
            self._demote("manual API override")

    def _check_promotion(self, goal_state: str) -> None:
        if self._is_live:
            return
        if goal_state == "LOSS_MODE":
            return
        if len(self._paper_trades) < 20:
            return
        wr = sum(self._paper_trades) / len(self._paper_trades)
        if wr >= PAPER_WR_GATE and self._positive_days >= PAPER_DAYS_GATE:
            log.info(
                "ModeSwitcher: PROMOTING to live  paper_wr=%.1f%%  pos_days=%d",
                wr*100, self._positive_days,
            )
            self._is_live = True
            insert_mode_event(self._conn, "PROMOTED_TO_LIVE",
                              f"paper_wr={wr:.2f} days={self._positive_days}",
                              wr, 0, self._last_day_pnl_rs)

    def _check_demotion(self, last_trade_pnl_rs: float) -> None:
        if not self._is_live:
            return
        if len(self._live_trades) >= 10:
            wr = sum(self._live_trades) / len(self._live_trades)
            if wr < LIVE_WR_DEMOTION:
                self._demote(f"live WR {wr:.1%} < {LIVE_WR_DEMOTION:.1%} over last 10 trades")

    def _demote(self, reason: str) -> None:
        if not self._is_live:
            return
        log.warning("ModeSwitcher: DEMOTING to paper  reason=%s", reason)
        self._is_live           = False
        self._flatten_requested = True   # engine must flatten before next arm
        live_wr = sum(self._live_trades)/len(self._live_trades) if self._live_trades else 0
        insert_mode_event(self._conn, "DEMOTED_TO_PAPER", reason,
                          0, live_wr, self._last_day_pnl_rs)

    @property
    def is_live(self) -> bool:
        return self._is_live

    @property
    def flatten_requested(self) -> bool:
        return self._flatten_requested

    def clear_flatten(self) -> None:
        self._flatten_requested = False
```

### Task 6.3 — Import `insert_mode_event`

At top of `mode_switcher.py`:
```python
from db import insert_mode_event
```

---

## Phase 7 — Engine Integration

**File: `advanced-delta/trader/engine.py`** — modify the copied base.

### Task 7.1 — Import all 5 new components

Add to imports at top of `engine.py`:
```python
from goal_tracker      import GoalTracker
from regime_detector   import RegimeDetector
from strategy_selector import StrategySelector
from contract_sizer    import ContractSizer
from mode_switcher     import ModeSwitcher
```

### Task 7.2 — Instantiate in `OcoEngine.__init__()`

Add after existing field declarations:
```python
# Adaptive system components
self.goal_tracker       = None   # initialized in run() after conn is available
self.regime_detector    = RegimeDetector()
self.strategy_selector  = StrategySelector()
self.contract_sizer     = ContractSizer()
self.mode_switcher      = None   # initialized in run()
self._active_variant    = None   # current VariantConfig
```

### Task 7.3 — Initialize DB-dependent components in `run()`

At the top of `run()`, after `upsert_state(conn, status="STOPPED")`:
```python
self.goal_tracker  = GoalTracker(conn)
self.mode_switcher = ModeSwitcher(conn, start_live=not self.dry_run)
```

### Task 7.4 — Replace hardcoded `_arm_oco()` logic

The current `_arm_oco()` has hardcoded session, cooldown, and Saturday filter.
Replace those sections entirely with:

```python
async def _arm_oco(self, conn, cfg, bid, ask) -> None:
    if len(self._bar_history) < 2:
        return

    # ── Flatten gate (mode switcher requested flatten) ──────────────────
    if self.mode_switcher and self.mode_switcher.flatten_requested:
        log.info("mode_switcher requested flatten — skipping arm, waiting for flat")
        return

    # ── Get active variant from selector ────────────────────────────────
    variant = self._active_variant
    if variant is None:
        return

    # ── Boom override (bypasses cooldown if momentum burst detected) ────
    boom = False
    if variant.boom_fn is not None:
        boom = variant.boom_fn(self._bar_history)

    # ── Cooldown gate ────────────────────────────────────────────────────
    if not boom:
        cd = variant.cooldown(self.loss_streak)
        if self.bars_since_close < cd:
            log.debug("cooldown %d/%d bars (streak=%d variant=%s)",
                      self.bars_since_close, cd, self.loss_streak, variant.name)
            return

    # ── Session gate (from active variant) ───────────────────────────────
    now_utc = datetime.now(timezone.utc)
    if not variant.session_fn(now_utc):
        log.debug("session gate: blocked by variant=%s at UTC %02d:xx", variant.name, now_utc.hour)
        return

    # ── Daily loss limit ─────────────────────────────────────────────────
    daily_pnl = daily_realised_pnl(conn)
    if daily_pnl <= -cfg.max_daily_loss_usd:
        log.warning("daily loss limit reached — stopping")
        self.state    = "STOPPED"
        self._running = False
        if self._stop_evt:
            self._stop_evt.set()
        return

    # ── Contracts from sizer ─────────────────────────────────────────────
    contracts = self.contract_sizer.size(self.goal_tracker.state) if self.goal_tracker else cfg.contracts
    # Override cfg.contracts for this arm only (don't mutate cfg)
    # Pass contracts through to _enter() via a local override
    self._next_contracts = contracts

    # ── Donchian + arm ───────────────────────────────────────────────────
    high = max(h for h, _ in self._bar_history)
    low  = min(l for _, l in self._bar_history)
    mid  = (high + low) / 2.0

    self.buy_stop  = round(mid + cfg.distance, 2)
    self.sell_stop = round(mid - cfg.distance, 2)
    self.level_bar = self.bar_minute
    self.cycles   += 1
    self.state     = "PENDING"

    log.info("ARM #%d  variant=%s  ref=%.2f  BUY>%.2f  SELL<%.2f  contracts=%d",
             self.cycles, variant.name, mid, self.buy_stop, self.sell_stop, contracts)
```

### Task 7.5 — Update `_on_bar_close()` to drive adaptive components

At the START of `_on_bar_close()`, before anything else:
```python
# ── Drive adaptive components ────────────────────────────────────────────
if self.goal_tracker:
    self.goal_tracker.on_bar_close()
self.regime_detector.update(self.bar_high, self.bar_low,
                             (self.bar_high + self.bar_low) / 2)
self._active_variant = self.strategy_selector.select(
    self.goal_tracker.state if self.goal_tracker else "CHASE_MODE",
    self.regime_detector.regime,
)
```

Add at end of `_on_bar_close()` (for daily reset at midnight):
```python
# ── Midnight daily reset ─────────────────────────────────────────────────
now_utc = datetime.now(timezone.utc)
if now_utc.hour == 0 and now_utc.minute < 5:   # first bar of new UTC day
    if self.contract_sizer:
        self.contract_sizer.reset_day()
    if self.mode_switcher and self.goal_tracker:
        self.mode_switcher.on_day_close(
            self.goal_tracker.daily_pnl_rs,
            self.goal_tracker.state,
        )
```

### Task 7.6 — Update `_close_trade()` to notify contract sizer and mode switcher

At end of `_close_trade()`, after `self.state = "WAITING"`:
```python
net_rs = net_pnl * INR_RATE
if net_pnl >= 0:
    if self.contract_sizer: self.contract_sizer.record_win()
else:
    if self.contract_sizer: self.contract_sizer.record_loss()

if self.mode_switcher and self.goal_tracker:
    self.mode_switcher.record_trade(net_rs, self.goal_tracker.state)
```

### Task 7.7 — Use `_next_contracts` in `_enter()`

In `_enter()`, replace `cfg.contracts` with:
```python
contracts = getattr(self, "_next_contracts", cfg.contracts)
self._next_contracts = None   # reset after use
```
Apply this everywhere `cfg.contracts` is used for order sizing inside `_enter()`.

### Task 7.8 — ModeSwitcher controls `dry_run`

In `_enter()`, before placing a real order, check:
```python
effective_dry_run = self.dry_run or (self.mode_switcher and not self.mode_switcher.is_live)
if not effective_dry_run:
    # place real order
    ...
else:
    # dry run path
    ...
```

---

## Phase 8 — API Extensions

**File: `advanced-delta/api/main.py`**

### Task 8.1 — Add `/api/adaptive-status` endpoint

This is the main new endpoint. Returns full adaptive system state:

```python
@app.get("/api/adaptive-status")
def get_adaptive_status():
    # Read from DB (goal) + shadow_states.json (regime/variant/sizer)
    conn = get_db()
    
    # Goal state
    goal_row = conn.execute(
        "SELECT * FROM daily_goal WHERE date=date('now') ORDER BY updated_at DESC LIMIT 1"
    ).fetchone()
    
    # Mode history (last event)
    mode_row = conn.execute(
        "SELECT * FROM mode_history ORDER BY occurred_at DESC LIMIT 1"
    ).fetchone()

    # Adaptive state from JSON (written by engine)
    import json, os
    adv_file = os.getenv("DB_PATH", "/data/adv_oco.db").replace("adv_oco.db", "adaptive_state.json")
    adv = {}
    if os.path.exists(adv_file):
        with open(adv_file) as f:
            adv = json.load(f)

    return {
        "goal_state":      goal_row["goal_state"]   if goal_row else "CHASE_MODE",
        "daily_pnl_rs":    goal_row["daily_pnl_rs"] if goal_row else 0,
        "regime":          adv.get("regime", "NORMAL"),
        "net_move_pip":    adv.get("net_move_pip", 0),
        "avg_range_pip":   adv.get("avg_range_pip", 0),
        "active_strategy": adv.get("active_strategy", "V22"),
        "contracts_next":  adv.get("contracts_next", 1),
        "win_streak":      adv.get("win_streak", 0),
        "loss_streak":     adv.get("loss_streak", 0),
        "mode":            "live" if adv.get("is_live") else "paper",
        "last_mode_event": dict(mode_row) if mode_row else None,
    }
```

### Task 8.2 — Write adaptive state from engine

In `advanced-delta/trader/engine.py`, in `_on_bar_close()` after updating all components:
```python
import json
adv_state = {
    "regime":          self.regime_detector.regime,
    **self.regime_detector.debug_info,
    "active_strategy": self._active_variant.name if self._active_variant else "V22",
    "goal_state":      self.goal_tracker.state if self.goal_tracker else "CHASE_MODE",
    "daily_pnl_rs":    self.goal_tracker.daily_pnl_rs if self.goal_tracker else 0,
    "contracts_next":  self.contract_sizer.size(
                           self.goal_tracker.state if self.goal_tracker else "CHASE_MODE"),
    "win_streak":      self.contract_sizer.win_streak,
    "loss_streak":     self.contract_sizer.loss_streak,
    "is_live":         self.mode_switcher.is_live if self.mode_switcher else not self.dry_run,
}
adv_path = self._db_path.replace("adv_oco.db", "adaptive_state.json")
with open(adv_path, "w") as f:
    json.dump(adv_state, f)
```

Note: `self._db_path` needs to be stored in `__init__` from `cfg` or env. Add:
`self._db_path = os.getenv("DB_PATH", "/data/adv_oco.db")` to `__init__`.

### Task 8.3 — Add `/api/mode` endpoint

```python
@app.post("/api/mode")
def set_mode(body: dict):
    """Force paper or live mode. body = {"mode": "paper"|"live"}"""
    mode = body.get("mode", "paper")
    # Write to control table (engine polls it)
    conn = get_db()
    conn.execute("INSERT OR REPLACE INTO control (action) VALUES (?)", (f"mode_{mode}",))
    conn.commit()
    return {"ok": True, "mode": mode}
```

Handle `mode_paper` / `mode_live` in engine's `_check_control()`:
```python
elif action == "mode_paper":
    if self.mode_switcher: self.mode_switcher.force_paper()
elif action == "mode_live":
    if self.mode_switcher: self.mode_switcher._is_live = True   # manual promote
```

---

## Phase 9 — UI Advanced Dashboard

**File: `advanced-delta/ui/src/`**

### Task 9.1 — Create `AdaptiveStatusBar.jsx`

Shows goal state + regime + active strategy + mode in a horizontal bar at the top:

```
[ CHASE_MODE  Rs +320 ]  [ TRENDING  180pip ]  [ N03 boom/dyn3 ]  [ PAPER ]  [ 2 contracts ]
```

Color coding:
- LOSS_MODE → red background
- CHASE_MODE → orange
- CRUISE_MODE → teal  
- DONE_MODE → green

Fetch from `/api/adaptive-status` every 15 seconds.

### Task 9.2 — Create `StrategyComparisonPanel.jsx`

Identical to Track 1's `ShadowPanel.jsx` but fetches from `/api/shadow-summary`.
Add a "LIVE" badge to whichever strategy `active_strategy` is currently.

### Task 9.3 — Create `GoalProgressBar.jsx`

Visual progress bar showing:
```
LOSS     ─────── CHASE ──●──────────── CRUISE ──────────── DONE
-200          0       +320          500               1000+
```

Where `●` is the current daily P&L position.

### Task 9.4 — Wire all into main App

Replace the existing dashboard with the new one. Keep all existing panels (status, bid/ask,
trade history). Add at top:
1. `<AdaptiveStatusBar />` (full width)
2. `<GoalProgressBar />` (full width)
3. Existing status panels
4. `<StrategyComparisonPanel />` (full width)
5. Existing trade history table

---

## Phase 10 — Docker + Coolify Deployment

### Task 10.1 — Verify docker-compose builds locally

```bash
cd advanced-delta
docker-compose build
```
Fix any Dockerfile issues (Python deps, npm build).

### Task 10.2 — Create Coolify app for advanced-delta

In Coolify → New Application:
- Source: same Git repo
- Branch: `feat/advanced-delta`
- Docker Compose file: `advanced-delta/docker-compose.yml`
- Name: `mt5-advanced`

### Task 10.3 — Set environment variables in Coolify (advanced app)

```
DELTA_ENV           = testnet
DRY_RUN             = true          ← start paper, promote manually later
AUTO_START          = true
DELTA_SYMBOL        = BTCUSD
DELTA_API_KEY       = <testnet key>
DELTA_API_SECRET    = <testnet secret>
GOAL_LOSS_THRESHOLD = -200
GOAL_DAILY_TARGET   = 500
GOAL_DONE_THRESHOLD = 1000
PAPER_WR_GATE       = 0.65
PAPER_DAYS_GATE     = 3
API_PORT            = 3021
UI_PORT             = 3020
LOG_LEVEL           = INFO
```

### Task 10.4 — Validate deployment

1. `GET /api/adaptive-status` → shows goal_state, regime, active_strategy
2. `GET /api/shadow-summary` → 5 strategy cards
3. UI shows AdaptiveStatusBar + GoalProgressBar
4. Watch logs for first bar close — confirm:
   - `GoalTracker: CHASE_MODE` (Rs 0 start of day)
   - `RegimeDetector: NORMAL` (or TRENDING/CHOPPY based on market)
   - `StrategySelector: V22 → N03` or similar
   - Shadow tracker writing trades to DB

### Task 10.5 — Run paper for 3 days before any live trade

Do NOT set `DRY_RUN=false` until:
- 3 consecutive calendar days of paper P&L > 0
- Paper WR ≥ 65% over 20 trades
- Zero engine crashes or orphaned trades

The `ModeSwitcher` will auto-promote when criteria are met, OR you can manually promote
via `POST /api/mode {"mode": "live"}`.

---

## Files Created Summary

```
advanced-delta/
  trader/
    engine.py              copied + modified (Phase 7, ~8 changes)
    config.py              copied unchanged
    db.py                  copied + extended (Phase 1, +4 tables/functions)
    goal_tracker.py        NEW ~80 lines (Phase 2)
    regime_detector.py     NEW ~70 lines (Phase 3)
    strategy_selector.py   NEW ~100 lines (Phase 4)
    variant_config.py      NEW ~25 lines (Phase 4)
    contract_sizer.py      NEW ~60 lines (Phase 5)
    mode_switcher.py       NEW ~100 lines (Phase 6)
    shadow_tracker.py      copied from Track 1 (Phase 0)
    delta_client.py        copied unchanged
    delta_ws.py            copied unchanged
    main.py                copied unchanged
    Dockerfile             copied unchanged
  api/
    main.py                copied + extended (Phase 8, +3 endpoints)
    db.py                  copied unchanged
    models.py              copied unchanged
    Dockerfile             copied unchanged
    requirements.txt       copied unchanged
  ui/src/
    AdaptiveStatusBar.jsx  NEW (Phase 9)
    GoalProgressBar.jsx    NEW (Phase 9)
    StrategyComparisonPanel.jsx  NEW (Phase 9)
    App.jsx                modified to include new panels
    [all other files]      copied unchanged
  docker-compose.yml       NEW (Phase 0)
```

**New code: ~600 lines. Modified: ~40 lines. Copied unchanged: ~1,000 lines.**

---

## Security Constraints (carry-forward, non-negotiable)

1. Never commit `.env` — all secrets in Coolify env vars
2. `DRY_RUN=true` for first 3 days minimum
3. `contracts` ≤ 1 until 20+ live testnet trades validated
4. `ModeSwitcher` auto-demotion is active — do not disable
5. Advanced app runs on separate DB volume (`adv_delta_data`) — no shared state with current deployment
6. `DELTA_API_KEY` / `DELTA_API_SECRET` are testnet keys only until Phase 2 paper run passes gate

---

*Plan created: 2026-12-10 | Branch: feat/advanced-delta | Ports: API=3021, UI=3020*
