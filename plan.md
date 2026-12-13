# Architecture Plan — Shadow-Driven Execution with User Strategy Selection

## Current State

```
Shadow Tracker (5 virtual strategies)   ← runs on WS ticks, never places orders
        ↓ no connection
Live Engine (fixed V22-equivalent)      ← places real orders independently
```

The live engine is a hardcoded copy of V22 logic. Shadows are purely for observation.
They never talk to each other.

## Target Architecture

```
Shadow Tracker (5 virtual strategies)
        ↓ signals (direction + midpoint at bar close)
Strategy Router (new, inside same process)
  "user selected N03 and V22-shad — take their signals"
        ↓ when selected strategy arms
Live Executor (stripped engine — just places and manages orders)
        ↓
Delta Exchange API
```

No new container. All in one process. The router is ~50 lines in `engine.py`.

---

## User-Controlled Strategy Selection

The user manually picks which 1–2 strategies the live engine follows via the Config panel.
No auto-selection based on performance.

New config field: `active_strategy: str` (default `"V22-shad"`)
- Stored in DB config table
- Editable from UI Config panel (dropdown: N03, V12, V22-shad, N11, N12)
- The router reads this at bar close and only acts on the selected strategy's signal

Future: `active_strategy` could become a comma-separated list for multi-strategy
execution (2 simultaneous contracts).

---

## Files to Change

### 1. `trader/shadow_tracker.py`
- Add `get_signal(strategy_name) -> dict | None` method
- Returns `{direction, midpoint, sl, strategy}` if that strategy just armed, else None
- Already has all the state needed (current_state, direction)

### 2. `trader/engine.py`
- Remove own strategy logic (Donchian midpoint calc, arm check)
- Replace with: at bar close, call `shadow.get_signal(cfg.active_strategy)`
- If signal returned: place OCO orders using that signal's midpoint/sl
- SL management and trailing remain unchanged (pure execution)
- Emergency guard remains unchanged (tick-level protection)

### 3. `trader/config.py`
- Add `active_strategy: str = "V22-shad"` to `TradingConfig`
- Add to `load_trading_config()`

### 4. `trader/db.py`
- Add `active_strategy TEXT NOT NULL DEFAULT 'V22-shad'` column to config table
- Migration guard: `ALTER TABLE config ADD COLUMN IF NOT EXISTS active_strategy`

### 5. `api/models.py`
- `ConfigData`: add `active_strategy: str = "V22-shad"`
- `ConfigPatch`: add `active_strategy: Optional[str] = None`

### 6. `ui/src/components/ConfigPanel.tsx`
- Add strategy selector dropdown under "Live Engine" section
- Options: N03, V12, V22-shad, N11, N12
- Label: "Active Strategy" with note "Live engine will follow this strategy's signals"

---

## Signal Contract

At every 5m bar close, the shadow tracker produces a signal for each strategy:

```python
@dataclass
class StrategySignal:
    strategy:  str           # "N03", "V12", etc.
    armed:     bool          # True = strategy wants to place OCO this bar
    direction: str | None    # "BUY" or "SELL" (None if not armed)
    buy_stop:  float | None  # OCO buy leg price
    sell_stop: float | None  # OCO sell leg price
    sl:        float | None  # initial stop-loss price
```

The live executor receives this signal and places orders if `armed=True`.
It does not re-evaluate the strategy logic — the shadow already did that.

---

## Execution Flow (bar close)

```
1. Bar closes (5-min candle complete)
2. ShadowTracker.on_bar_close() runs all 5 strategies → updates their state
3. Router: shadow.get_signal(cfg.active_strategy)
4. If signal.armed:
   a. Check active_strategy is in-session (use strategy's own session_fn)
   b. Check executor has no open trade
   c. Place OCO: buy_stop above, sell_stop below
5. If not armed: nothing (cooldown, out-of-session, etc. already handled by shadow)
```

The executor never needs to know why the strategy didn't arm — the shadow handles
all that (session filter, cooldown, streak logic).

---

## What Does NOT Change

- Shadow tracker internals (all 5 strategies keep running exactly as now)
- SL management on open trades (bar-close trail check, emergency guard)
- Warmup logic (candles → rebuild Donchian history for all shadows)
- DB persistence of state
- All 5 shadows still visible on dashboard
- Cooldown / session logic lives in shadow tracker — executor is dumb

---

## Migration Plan

1. Add `active_strategy` to DB, config, models, API — backward compatible
2. Implement `ShadowTracker.get_signal()` — read-only, non-breaking
3. Refactor engine: replace own arm logic with shadow signal read
4. Update UI: add strategy selector dropdown
5. Test on testnet: select V22-shad (matches current behavior), verify no regression
6. Then test switching to N03: verify live engine follows N03 signals

---

## Open Questions

- **Multi-strategy**: When running 2 strategies simultaneously, do they share one
  contract each, or does the user set contracts-per-strategy?
  → Deferred. For now: 1 strategy, 1 contract.

- **Conflict resolution**: If N03 wants BUY and V12 wants SELL simultaneously,
  which wins? → Deferred. For now: only 1 active strategy at a time.

- **Cooldown sync**: The live executor currently tracks its own loss_streak/bsc.
  After refactor, should the shadow's streak drive the live cooldown, or should the
  executor track real trade outcomes separately?
  → Executor tracks its own real outcomes (fills, not shadow virtual trades).
  Shadow streak is used only for arming decisions. Real streak persists in DB.
