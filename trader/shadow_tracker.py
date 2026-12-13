"""Shadow strategy tracker — runs N virtual OCO strategies on live bar data.

Each ShadowStrategy mirrors the Phase 4B candle-close SL engine but never
places real orders. Results are written to the shadow_trades DB table and
to shadow_states.json for the API.
"""
from __future__ import annotations

import json
import os
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Optional

from db import insert_shadow_trade

# ── signal contract ───────────────────────────────────────────────────────────

@dataclass
class StrategySignal:
    strategy:  str
    buy_stop:  float
    sell_stop: float


# ── constants (copied from config.py — no import to avoid circular deps) ──────

PIP            = 0.50
BASE_QTY       = 0.001
FEE_RATE       = 0.0005
INR_RATE       = 85.7
ENTRY_OFFSET   = 10      # pips above/below Donchian mid
SL_PIPS        = 20
TRAIL_ACTIVATE = 12      # pips of profit before trail locks in
TRAIL_DIST     = 8       # pips from peak at which trail SL sits
TRAIL_STEP     = 4       # minimum pip movement before trail ratchets
ENTRY_SLIP     = 2       # pips of simulated entry slippage
SL_SLIP        = 3       # pips of simulated SL slippage
DONCHIAN       = 20      # bars for Donchian channel
PENDING_EXPIRY = 2       # bars before un-filled OCO expires

_STATES_PATH = os.getenv("DB_PATH", "/data/oco.db").replace("oco.db", "shadow_states.json")


# ── helpers ───────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def calc_net(direction: int, entry: float, exit_price: float, reason: str):
    """Return (net_usd, net_rs) for a 1-contract shadow trade."""
    sign     = 1 if direction == 1 else -1
    raw_pips = (exit_price - entry) * sign / PIP
    sl_s     = SL_SLIP if reason == "sl" else 0
    gross    = (raw_pips - ENTRY_SLIP - sl_s) * PIP * BASE_QTY
    fee      = entry * BASE_QTY * FEE_RATE * 2
    net      = gross - fee
    return net, net * INR_RATE


# ── session and cooldown functions ────────────────────────────────────────────

def sess_all(dt: datetime) -> bool:  return True
def sess_ny(dt: datetime) -> bool:   return 13 <= dt.hour < 21
def sess_golden(dt: datetime) -> bool: return 14 <= dt.hour < 17
def sess_overlap(dt: datetime) -> bool: return 13 <= dt.hour < 16
def sess_v22(dt: datetime) -> bool:  return (13 <= dt.hour < 21) and dt.weekday() != 5


def cd_n03(streak: int) -> int:
    return 20 if streak >= 3 else (10 if streak > 0 else 3)

def cd_v12(streak: int) -> int:
    return 40 if streak >= 3 else (20 if streak > 0 else 3)

def cd_v22(streak: int) -> int:
    return 30 if streak >= 3 else (15 if streak > 0 else 5)


# ── dataclass for active trade ────────────────────────────────────────────────

@dataclass
class ShadowTrade:
    direction:  int         # 1=BUY, -1=SELL
    entry:      float
    sl:         float
    initial_sl: float
    peak:       float
    trail:      bool
    opened_at:  str


# ── single strategy ───────────────────────────────────────────────────────────

class ShadowStrategy:
    def __init__(
        self,
        name:       str,
        session_fn: Callable[[datetime], bool],
        cd_fn:      Callable[[int], int],
        boom:       bool = False,
    ) -> None:
        self.name       = name
        self.session_fn = session_fn
        self.cd_fn      = cd_fn
        self.boom       = boom

        self.state:     str                    = "WAITING"
        self.active:    Optional[ShadowTrade]  = None
        self.bsc:       int                    = 999   # bars since close
        self.streak:    int                    = 0     # consecutive losses
        self.buy_stop:  float                  = 0.0
        self.sell_stop: float                  = 0.0
        self.level_bar_dt: Optional[datetime]  = None
        self.bar_history: deque                = deque(maxlen=DONCHIAN + 3)
        self._last_signal: Optional[StrategySignal] = None  # consumed by get_signal()

    # ── public entry point ────────────────────────────────────────────────────

    def step(
        self,
        bar_h:     float,
        bar_l:     float,
        bar_close: float,
        dt:        datetime,
    ) -> Optional[dict]:
        """Process one completed bar. Returns closed trade dict or None."""
        # Clear any signal from the previous bar — signals are single-bar valid.
        # If the live engine was ACTIVE last bar and missed it, the stale Donchian
        # levels would cause a wrong entry on the next arm attempt.
        self._last_signal = None
        result = None

        if self.state == "ACTIVE" and self.active:
            result = self._manage_active(bar_h, bar_l, dt)

        elif self.state == "PENDING":
            self._check_pending_expiry(dt)

        if self.state == "WAITING":
            self.bsc += 1
            result = result or self._try_arm(bar_h, bar_l, bar_close, dt)

        self.bar_history.append((bar_h, bar_l, bar_close))
        return result

    # ── ACTIVE management ─────────────────────────────────────────────────────

    def _manage_active(self, bar_h: float, bar_l: float, dt: datetime) -> Optional[dict]:
        t = self.active
        assert t is not None

        # Update peak
        if t.direction == 1:
            t.peak = max(t.peak, bar_h)
        else:
            t.peak = min(t.peak, bar_l)

        # Activate trail
        profit_pips = abs(t.peak - t.entry) / PIP
        if not t.trail and profit_pips >= TRAIL_ACTIVATE:
            t.trail = True

        # Ratchet trail SL
        if t.trail:
            if t.direction == 1:
                new_sl = t.peak - TRAIL_DIST * PIP
                if new_sl > t.sl + TRAIL_STEP * PIP:
                    t.sl = new_sl
            else:
                new_sl = t.peak + TRAIL_DIST * PIP
                if new_sl < t.sl - TRAIL_STEP * PIP:
                    t.sl = new_sl

        # SL check (candle-close)
        sl_hit = (t.direction == 1 and bar_l <= t.sl) or \
                 (t.direction == -1 and bar_h >= t.sl)

        if sl_hit:
            exit_p = t.sl
            reason = "trail" if t.trail else "sl"
            net, net_rs = calc_net(t.direction, t.entry, exit_p, reason)
            trade_dict = {
                "direction":  "BUY" if t.direction == 1 else "SELL",
                "entry":      t.entry,
                "exit_price": exit_p,
                "initial_sl": t.initial_sl,
                "net_pnl":    net,
                "net_pnl_rs": net_rs,
                "reason":     reason,
                "opened_at":  t.opened_at,
                "closed_at":  dt.isoformat(),
            }
            if net < 0:
                self.streak += 1
            else:
                self.streak = 0
            self.active = None
            self.state  = "WAITING"
            self.bsc    = 0
            return trade_dict

        return None

    # ── PENDING expiry ────────────────────────────────────────────────────────

    def _check_pending_expiry(self, dt: datetime) -> None:
        if self.level_bar_dt is None:
            return
        elapsed_secs = (dt - self.level_bar_dt).total_seconds()
        if elapsed_secs >= PENDING_EXPIRY * 5 * 60:
            self.state     = "WAITING"
            self.buy_stop  = 0.0
            self.sell_stop = 0.0

    # ── WAITING → arm → fill ──────────────────────────────────────────────────

    def _try_arm(
        self,
        bar_h:     float,
        bar_l:     float,
        bar_close: float,
        dt:        datetime,
    ) -> Optional[dict]:
        # Boom override: 3-bar net move > 150 pips bypasses cooldown
        if self.boom and len(self.bar_history) >= 3:
            net_move = abs(self.bar_history[-1][2] - self.bar_history[-3][2])
            if net_move > 150 * PIP:
                pass  # fall through — skip cooldown check
            elif self.bsc < self.cd_fn(self.streak):
                return None
        elif self.bsc < self.cd_fn(self.streak):
            return None

        if not self.session_fn(dt):
            return None

        if len(self.bar_history) < DONCHIAN:
            return None

        # Donchian midpoint
        highs = [b[0] for b in list(self.bar_history)[-DONCHIAN:]]
        lows  = [b[1] for b in list(self.bar_history)[-DONCHIAN:]]
        wh = max(highs)
        wl = min(lows)
        mid = (wh + wl) / 2.0

        buy_s  = mid + ENTRY_OFFSET * PIP
        sell_s = mid - ENTRY_OFFSET * PIP

        self.buy_stop  = buy_s
        self.sell_stop = sell_s
        self.level_bar_dt = dt
        self._last_signal = StrategySignal(
            strategy  = self.name,
            buy_stop  = buy_s,
            sell_stop = sell_s,
        )

        # Same-bar fill check
        if bar_h >= buy_s:
            self._fill(1, buy_s, dt)
            return None
        elif bar_l <= sell_s:
            self._fill(-1, sell_s, dt)
            return None
        else:
            self.state = "PENDING"
            return None

    def _fill(self, direction: int, entry: float, dt: datetime) -> None:
        sl = entry - SL_PIPS * PIP * direction
        self.active = ShadowTrade(
            direction  = direction,
            entry      = entry,
            sl         = sl,
            initial_sl = sl,
            peak       = entry,
            trail      = False,
            opened_at  = dt.isoformat(),
        )
        self.state = "ACTIVE"


# ── container ─────────────────────────────────────────────────────────────────

class ShadowTracker:
    def __init__(self) -> None:
        self.strategies = [
            ShadowStrategy("N03",      sess_all,     cd_n03, boom=True),
            ShadowStrategy("V12",      sess_all,     cd_v12, boom=False),
            ShadowStrategy("V22-shad", sess_v22,     cd_v22, boom=False),
            ShadowStrategy("N11",      sess_golden,  cd_v22, boom=False),
            ShadowStrategy("N12",      sess_overlap, cd_v22, boom=False),
        ]

    def on_bar_close(
        self,
        bar_h:     float,
        bar_l:     float,
        bar_close: float,
        dt:        datetime,
        conn,
    ) -> None:
        for s in self.strategies:
            closed = s.step(bar_h, bar_l, bar_close, dt)
            if closed:
                insert_shadow_trade(conn, s.name, closed)

        # Write live states to JSON for API to read
        try:
            with open(_STATES_PATH, "w") as f:
                json.dump(self.current_states(), f)
        except Exception:
            pass

    def get_signal(self, strategy_name: str) -> "StrategySignal | None":
        """Return and clear the pending signal for strategy_name, or None.

        Called by the live engine immediately after on_bar_close().  One-shot:
        the signal is cleared after reading so it can only trigger one trade.
        """
        for s in self.strategies:
            if s.name == strategy_name:
                sig = s._last_signal
                s._last_signal = None
                return sig
        return None

    def current_states(self) -> list[dict]:
        now_utc = datetime.now(timezone.utc)
        return [
            {
                "strategy":        s.name,
                "state":           s.state,
                "streak":          s.streak,
                "bsc":             s.bsc,
                "cooldown_needed": s.cd_fn(s.streak),
                "in_session":      s.session_fn(now_utc),
                "entry":           s.active.entry if s.active else None,
                "current_sl":      s.active.sl    if s.active else None,
                "direction":       ("BUY" if s.active.direction == 1 else "SELL") if s.active else None,
            }
            for s in self.strategies
        ]
