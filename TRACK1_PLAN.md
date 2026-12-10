# Track 1 — Testnet Live Deployment + Shadow Strategy Tracker

**Goal:** Deploy the existing V22 strategy on Delta Exchange testnet today, while simultaneously
running 4 shadow strategies (N03, V12, N11, N12) in virtual mode on the same live bar data.
UI shows a real-time comparison of all 5 strategies side by side.

**Deadline:** Live by 2 PM IST (08:30 UTC) today.

**Repository:** `E:\PROJECTS\MT5-delta\` — branch `feat/delta-exchange`  
**Deployment:** Coolify auto-deploy on push to main → `https://deltaapi.qdeploy.online`  
**Current state:** Bot deployed in DRY_RUN=true (paper). Engine is Phase 4B complete.  
**What changes:** Add shadow tracker + UI panel + flip to testnet live orders.

---

## Phase Overview

```
Phase 1 — Shadow Tracker Core     (~60 min)  trader/shadow_tracker.py + db.py
Phase 2 — Wire into Engine        (~20 min)  trader/engine.py (3 call sites)
Phase 3 — API Endpoint            (~20 min)  api/main.py
Phase 4 — UI Panel                (~45 min)  ui/src/
Phase 5 — Deploy                  (~15 min)  Coolify env vars + git push
```

**Total: ~2.5 hours. Start immediately.**

---

## Existing Codebase Context

Before writing any code, read these files to understand current interfaces:
- `trader/engine.py` — look for `_on_bar_close()`, `_close_trade()`, `_bar_history`
- `trader/db.py` — understand `insert_trade()`, `upsert_state()`, `init_db()`
- `trader/config.py` — constants: PIP=0.50, BASE_QTY=0.001, FEE_RATE=0.0005, INR_RATE=85.7
- `api/main.py` — understand existing endpoint patterns
- `ui/src/App.jsx` or main component — understand current state display

---

## Phase 1 — Shadow Tracker Core

### Task 1.1 — Add `shadow_trades` table to `trader/db.py`

In `init_db()`, add this table creation after the existing table creations:

```sql
CREATE TABLE IF NOT EXISTS shadow_trades (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy    TEXT    NOT NULL,
    direction   TEXT,
    entry       REAL,
    exit_price  REAL,
    initial_sl  REAL,
    net_pnl     REAL,
    net_pnl_rs  REAL,
    reason      TEXT,
    opened_at   TEXT,
    closed_at   TEXT
)
```

Add this function to `db.py`:

```python
def insert_shadow_trade(conn, strategy: str, trade: dict) -> None:
    conn.execute(
        """INSERT INTO shadow_trades
           (strategy, direction, entry, exit_price, initial_sl,
            net_pnl, net_pnl_rs, reason, opened_at, closed_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (strategy,
         trade["direction"], trade["entry"], trade["exit_price"],
         trade["initial_sl"], trade["net_pnl"], trade["net_pnl_rs"],
         trade["reason"], trade["opened_at"], trade["closed_at"]),
    )
    conn.commit()

def shadow_summary_today(conn) -> list[dict]:
    """Returns today's shadow trades grouped by strategy."""
    rows = conn.execute(
        """SELECT strategy,
                  COUNT(*) as n,
                  SUM(CASE WHEN net_pnl > 0 THEN 1 ELSE 0 END) as wins,
                  SUM(net_pnl_rs) as net_rs,
                  MAX(closed_at) as last_trade
           FROM shadow_trades
           WHERE date(closed_at) = date('now')
           GROUP BY strategy"""
    ).fetchall()
    return [dict(r) for r in rows]
```

### Task 1.2 — Create `trader/shadow_tracker.py`

Create this file from scratch. It implements the OCO backtest logic (candle-close SL, same as Phase 4B) for multiple strategies simultaneously, running off the same bar feed as the live engine. No Delta API calls ever.

**Constants** (copy from config.py — do not import to avoid circular deps):
```python
PIP            = 0.50
BASE_QTY       = 0.001
FEE_RATE       = 0.0005
INR_RATE       = 85.7
ENTRY_OFFSET   = 10      # pips
SL_PIPS        = 20
TRAIL_ACTIVATE = 12
TRAIL_DIST     = 8
TRAIL_STEP     = 4
ENTRY_SLIP     = 2       # pips
SL_SLIP        = 3       # pips
DONCHIAN       = 20      # bars
PENDING_EXPIRY = 2       # bars
```

**Strategy definitions** (hardcoded — these are the top 6 from 60-day backtest):

| name     | session_hours (UTC)      | cd_win | cd_loss | cd_streak3 | boom |
|----------|--------------------------|--------|---------|------------|------|
| N03      | all 24h                  | 3      | 10      | 20         | yes  |
| V12      | all 24h                  | 3      | 20      | 40         | no   |
| V22-live | NY 13-21 + no Saturday   | 5      | 15      | 30         | no   |
| N11      | golden 14-17 UTC         | 5      | 15      | 30         | no   |
| N12      | overlap 13-16 UTC        | 5      | 15      | 30         | no   |

Note: V22-live is NOT a shadow — it IS the live strategy. Include it in shadow tracker
only if `dry_run=True` (so in live mode, V22 P&L comes from real trades table, not shadow).
In practice: always track all 5 as shadows for comparison. The live strategy's real trades
are separately stored in `trades` table. The shadow V22 entries are for drift comparison only.

**ShadowTrade dataclass:**
```python
@dataclass
class ShadowTrade:
    direction: int      # 1=BUY, -1=SELL
    entry: float
    sl: float
    initial_sl: float
    peak: float
    trail: bool
    opened_at: str      # ISO UTC
```

**ShadowStrategy class** — one instance per strategy:

Fields:
- `name: str`
- `session_fn: callable`  — `fn(dt) -> bool`
- `cd_fn: callable`       — `fn(streak) -> int`
- `boom: bool`
- `state: str`            — "WAITING" | "PENDING" | "ACTIVE"
- `active: Optional[ShadowTrade]`
- `bsc: int`              — bars since close (init=999)
- `streak: int`           — consecutive losses
- `buy_stop: float`
- `sell_stop: float`
- `level_bar_dt: Optional[datetime]`
- `bar_history: deque`    — deque of `(high, low)` tuples, maxlen=DONCHIAN+3

Method: `step(bar_h, bar_low, bar_close, dt) -> Optional[dict]`
Returns a closed trade dict if a trade closed this bar, else None.

**step() logic** (this is the same as the Phase 4B candle-close engine):

```
1. ACTIVE state — candle-close SL + trail check:
   - Update peak using bar_h (BUY) or bar_l (SELL)
   - Check if trail activates (peak - entry >= TRAIL_ACTIVATE * PIP)
   - Ratchet trail SL (candle-close)
   - Check if bar_l <= sl (BUY) or bar_h >= sl (SELL) → close trade
   - If closed: compute net_pnl, return trade dict, set state=WAITING, bsc=0

2. PENDING state — check expiry:
   - If (dt - level_bar_dt) >= PENDING_EXPIRY * 5 minutes → expire, state=WAITING

3. WAITING state — arm check:
   a. bsc += 1
   b. boom override: if self.boom and abs(bar_history[-1].close - bar_history[-3].close) > 150*PIP → skip cd
   c. cd = cd_fn(streak)
   d. if bsc < cd → return None
   e. session gate: if not session_fn(dt) → return None
   f. compute Donchian: wh=max(bar_history[-DONCHIAN:] highs), wl=min(lows)
   g. mid = (wh+wl)/2, buy_s = mid + ENTRY_OFFSET*PIP, sell_s = mid - ENTRY_OFFSET*PIP
   h. check breach vs current bar: if bar_h >= buy_s → simulate BUY entry
                                   elif bar_l <= sell_s → simulate SELL entry
   i. if entry: state=PENDING (then immediately check breach in same step — 
      actually in shadow mode bar-close, treat arm+fill as same bar if bar crosses level)
      Actually: set buy_stop/sell_stop, then immediately check if bar_h >= buy_stop (BUY) 
      or bar_l <= sell_stop (SELL) in same step → if yes, fill and go ACTIVE
      if not breached in same bar, state=PENDING, wait for next bar

4. Store (bar_h, bar_l, bar_close) in bar_history deque
```

**calc_net() function:**
```python
def calc_net(direction, entry, exit_price, reason):
    sign = 1 if direction == 1 else -1
    raw_pips = (exit_price - entry) * sign / PIP
    sl_s = SL_SLIP if reason == "sl" else 0
    gross = (raw_pips - ENTRY_SLIP - sl_s) * PIP * BASE_QTY * 1  # 1 contract always
    fee   = entry * BASE_QTY * 1 * FEE_RATE * 2
    net   = gross - fee
    return net, net * INR_RATE
```

**ShadowTracker class** — container for all strategies:

```python
class ShadowTracker:
    def __init__(self):
        self.strategies = [
            ShadowStrategy("N03",      sess_all,     cd_n03,  boom=True),
            ShadowStrategy("V12",      sess_all,     cd_v12,  boom=False),
            ShadowStrategy("V22-shad", sess_v22,     cd_v22,  boom=False),
            ShadowStrategy("N11",      sess_golden,  cd_v22,  boom=False),
            ShadowStrategy("N12",      sess_overlap, cd_v22,  boom=False),
        ]

    def on_bar_close(self, bar_h, bar_l, bar_close, dt, conn) -> None:
        for s in self.strategies:
            closed_trade = s.step(bar_h, bar_l, bar_close, dt)
            if closed_trade:
                insert_shadow_trade(conn, s.name, closed_trade)

    def current_states(self) -> list[dict]:
        """Returns live state of each strategy for API."""
        return [
            {
                "strategy":     s.name,
                "state":        s.state,
                "streak":       s.streak,
                "bsc":          s.bsc,
                "entry":        s.active.entry       if s.active else None,
                "current_sl":   s.active.sl          if s.active else None,
                "direction":    ("BUY" if s.active.direction==1 else "SELL") if s.active else None,
            }
            for s in self.strategies
        ]
```

**Session functions** (define at module level):
```python
from datetime import datetime, timezone

def sess_all(dt):       return True
def sess_ny(dt):        return 13 <= dt.hour < 21
def sess_golden(dt):    return 14 <= dt.hour < 17
def sess_overlap(dt):   return 13 <= dt.hour < 16
def sess_v22(dt):       return (13 <= dt.hour < 21) and dt.weekday() != 5
```

**Cooldown functions** (define at module level):
```python
def cd_n03(streak):
    return 20 if streak >= 3 else (10 if streak > 0 else 3)

def cd_v12(streak):
    return 40 if streak >= 3 else (20 if streak > 0 else 3)

def cd_v22(streak):
    return 30 if streak >= 3 else (15 if streak > 0 else 5)
```

---

## Phase 2 — Wire Shadow Tracker into Engine

**File: `trader/engine.py`**

### Task 2.1 — Import and instantiate

At the top of `OcoEngine.__init__()`, add:
```python
from shadow_tracker import ShadowTracker
self.shadow = ShadowTracker()
```

### Task 2.2 — Feed bar data to shadow tracker

In `_on_bar_close()`, after the ACTIVE state management block and before `_arm_oco()`, add:
```python
# Feed completed bar to shadow strategies (runs before arm so same bar data)
await asyncio.to_thread(
    self.shadow.on_bar_close,
    self.bar_high, self.bar_low,
    (self.bar_high + self.bar_low) / 2,   # close approx — use bar_low+bar_high midpoint
    datetime.now(timezone.utc),
    conn,
)
```

Note: use `self.bar_high` and `self.bar_low` which are the just-completed candle's H/L,
exactly the same values passed to `_candle_close_manage`. This ensures shadow tracks identically
to what the live engine sees.

### Task 2.3 — Expose shadow states via engine for API

Add a property to `OcoEngine`:
```python
@property
def shadow_states(self) -> list[dict]:
    return self.shadow.current_states()
```

The API service needs access to the engine instance. Check how `main.py` currently passes
the engine to the API — if the API reads from DB only, then shadow current_states needs
to also be stored in DB (see Task 3.2 below for the simpler DB-based approach).

**Simpler alternative** (recommended to avoid threading complexity):
Instead of exposing engine properties to API, write shadow current state to a JSON file
at each bar close:
```python
import json
with open("/data/shadow_states.json", "w") as f:
    json.dump(self.shadow.current_states(), f)
```
API reads that file. Simple, no IPC needed.

---

## Phase 3 — API Endpoint

**File: `api/main.py`**

### Task 3.1 — Import DB function

Add to imports:
```python
from db import shadow_summary_today
```

### Task 3.2 — Add `/api/shadow-summary` endpoint

```python
@app.get("/api/shadow-summary")
def get_shadow_summary():
    """Returns today's shadow P&L for all strategies + their live state."""
    conn = get_db()
    
    # Today's closed trade stats per strategy
    daily = shadow_summary_today(conn)
    daily_map = {r["strategy"]: r for r in daily}
    
    # Live states from JSON file written by engine
    import json, os
    states_file = os.getenv("DB_PATH", "/data/oco.db").replace("oco.db", "shadow_states.json")
    live_states = []
    if os.path.exists(states_file):
        with open(states_file) as f:
            live_states = json.load(f)
    states_map = {s["strategy"]: s for s in live_states}
    
    # Merge stats + live state
    strategies = ["N03", "V12", "V22-shad", "N11", "N12"]
    result = []
    for name in strategies:
        d = daily_map.get(name, {})
        s = states_map.get(name, {})
        n     = d.get("n", 0)
        wins  = d.get("wins", 0)
        result.append({
            "strategy":    name,
            "today_trades": n,
            "today_wins":  wins,
            "today_losses": n - wins,
            "today_wr":    round(wins/n*100, 1) if n > 0 else 0,
            "today_net_rs": round(d.get("net_rs", 0), 2),
            "current_state": s.get("state", "UNKNOWN"),
            "direction":    s.get("direction"),
            "entry":        s.get("entry"),
            "current_sl":   s.get("current_sl"),
        })
    
    return result
```

### Task 3.3 — Add `/api/shadow-trades` endpoint (for history)

```python
@app.get("/api/shadow-trades")
def get_shadow_trades(strategy: str = None, limit: int = 50):
    conn = get_db()
    if strategy:
        rows = conn.execute(
            "SELECT * FROM shadow_trades WHERE strategy=? ORDER BY closed_at DESC LIMIT ?",
            (strategy, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM shadow_trades ORDER BY closed_at DESC LIMIT ?",
            (limit,)
        ).fetchall()
    return [dict(r) for r in rows]
```

---

## Phase 4 — UI Strategy Comparison Panel

**Read the existing UI code first** to understand component structure before adding.

### Task 4.1 — Identify UI entry point

Look at `ui/src/` — find the main dashboard component (likely `App.jsx` or `Dashboard.jsx`).
Understand how it currently fetches `/api/status` and displays data.

### Task 4.2 — Add `ShadowPanel` component

Create `ui/src/ShadowPanel.jsx`:

```jsx
import { useEffect, useState } from "react";

const STRATEGY_LABELS = {
  "N03":      "N03 Boom/Aggr",
  "V12":      "V12 All/Consv",
  "V22-shad": "V22 NY/Dyn ★",
  "N11":      "N11 Golden",
  "N12":      "N12 Overlap",
};

const TIER_COLORS = {
  "N03":      "#ff6b35",   // orange — aggressive
  "V12":      "#ff9f1c",   // amber  — aggressive
  "V22-shad": "#2ec4b6",   // teal   — medium (live strategy)
  "N11":      "#4CAF50",   // green  — safe
  "N12":      "#66BB6A",   // green  — safe
};

export default function ShadowPanel() {
  const [data, setData] = useState([]);
  const [error, setError] = useState(null);

  useEffect(() => {
    const fetch_data = () => {
      fetch("/api/shadow-summary")
        .then(r => r.json())
        .then(setData)
        .catch(e => setError(e.message));
    };
    fetch_data();
    const interval = setInterval(fetch_data, 30000);  // refresh every 30s
    return () => clearInterval(interval);
  }, []);

  if (error) return <div style={{color:"red"}}>Shadow error: {error}</div>;

  return (
    <div style={{
      background: "#1a1a2e", border: "1px solid #333",
      borderRadius: 8, padding: "16px", marginTop: "16px"
    }}>
      <h3 style={{color:"#aaa", margin:"0 0 12px", fontSize:14}}>
        STRATEGY COMPETITION — TODAY (1 contract, shadow)
      </h3>
      <div style={{display:"flex", gap:10, flexWrap:"wrap"}}>
        {data.map(s => (
          <div key={s.strategy} style={{
            flex: "1 1 150px",
            background: "#0d0d1a",
            border: `1px solid ${TIER_COLORS[s.strategy] || "#555"}`,
            borderRadius: 6, padding: "12px",
            minWidth: 140,
          }}>
            <div style={{
              color: TIER_COLORS[s.strategy] || "#fff",
              fontWeight: "bold", fontSize: 13, marginBottom: 6
            }}>
              {STRATEGY_LABELS[s.strategy] || s.strategy}
            </div>
            <div style={{color:"#eee", fontSize:20, fontWeight:"bold"}}>
              Rs {s.today_net_rs >= 0 ? "+" : ""}{s.today_net_rs.toFixed(0)}
            </div>
            <div style={{color:"#aaa", fontSize:11, marginTop:4}}>
              {s.today_trades} trades · {s.today_wr}% WR
            </div>
            <div style={{
              color: s.current_state === "ACTIVE" ? "#4CAF50" : "#666",
              fontSize: 11, marginTop: 4
            }}>
              {s.current_state}
              {s.direction && ` · ${s.direction}`}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
```

### Task 4.3 — Add ShadowPanel to main dashboard

In the main dashboard component, import and add `<ShadowPanel />` below the existing
status section and above or below the trades table. Keep it non-intrusive — it should
not change existing layout, just append below.

```jsx
import ShadowPanel from "./ShadowPanel";

// Inside the JSX return, add after existing content:
<ShadowPanel />
```

---

## Phase 5 — Deploy to Testnet

### Task 5.1 — Verify code is correct before push

Run locally (if Python available):
```bash
cd E:\PROJECTS\MT5-delta
python -c "from trader.shadow_tracker import ShadowTracker; t = ShadowTracker(); print('OK')"
```
Fix any import errors.

### Task 5.2 — Git commit and push

```bash
git add trader/shadow_tracker.py trader/db.py trader/engine.py
git add api/main.py
git add ui/src/ShadowPanel.jsx ui/src/App.jsx   # (or whichever main component was edited)
git commit -m "feat: shadow strategy tracker + testnet live deploy prep"
git push origin feat/delta-exchange
```

Then merge to main (Coolify auto-deploys from main):
```bash
git checkout main
git merge feat/delta-exchange
git push origin main
```

### Task 5.3 — Set testnet environment variables in Coolify

Go to Coolify → MT5-delta project → trader service → Environment Variables.

**Set these values:**
```
DELTA_ENV       = testnet
DRY_RUN         = false
AUTO_START      = true
DELTA_SYMBOL    = BTCUSD
DELTA_API_KEY   = <testnet API key — user must provide>
DELTA_API_SECRET= <testnet API secret — user must provide>
LOG_LEVEL       = INFO
```

**IMPORTANT:** `DELTA_API_KEY` and `DELTA_API_SECRET` must be the **testnet** keys from
Delta Exchange testnet portal (cdn-ind.testnet.deltaex.org). Do NOT use prod keys.

### Task 5.4 — Confirm deployment

After Coolify redeploys (watch build logs):
1. Check `https://deltaapi.qdeploy.online/api/status` — should show `{"status":"WAITING"}`
2. Check `https://deltaapi.qdeploy.online/api/shadow-summary` — should show 5 strategies
3. Open UI — should show ShadowPanel with 5 strategy cards (all Rs 0 until first trade)
4. Wait for first bar close (5 min boundary) — shadow states should update
5. Wait for first ARM event in logs — PENDING state
6. Wait for first fill — ACTIVE state, shadow trades begin recording

### Task 5.5 — Confirm testnet orders appear on Delta

Log into Delta Exchange testnet portal → Positions tab.
After first fill, should see 1 open position in BTCUSD.
After SL hit, position should be flat.

---

## Security Checklist (do not skip)

- [ ] Only testnet API keys are used (`DELTA_ENV=testnet`)
- [ ] `contracts` is 1 (default, do not change)
- [ ] `DRY_RUN=false` only after shadow_tracker code is confirmed working in dry_run first
- [ ] No `.env` files committed to repo — all secrets in Coolify env vars only
- [ ] `auto_start=true` confirmed in env vars (bot starts automatically after Coolify redeploy)

---

## What Success Looks Like (end of day today)

By midnight IST:
- Testnet has real fills — entry prices, SL hits, all logged
- `shadow_trades` table has hundreds of rows for N03/V12/N11/N12/V22
- UI shows comparative P&L across all 5 strategies
- If today is trending: N03 shadow should show significantly more Rs than V22 live
- If today is choppy: N11/N12 shadows show less loss than N03

This one day of data answers: **are the 60-day backtest rankings holding up on live bar data?**

---

## Files Changed Summary

```
trader/shadow_tracker.py  — NEW  (~150 lines)
trader/db.py              — ADD  shadow_trades table + 2 functions (~25 lines)
trader/engine.py          — ADD  ShadowTracker instantiation + 1 bar-close call (~10 lines)
api/main.py               — ADD  2 new endpoints (~40 lines)
ui/src/ShadowPanel.jsx    — NEW  (~80 lines)
ui/src/App.jsx            — ADD  import + 1 JSX line
```

Total new code: ~315 lines. No existing logic changed.

---

*Plan created: 2026-12-10 | Branch: feat/delta-exchange | Deploy target: main → Coolify*
