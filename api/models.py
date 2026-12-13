"""Pydantic models for the api service request/response shapes."""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel


# ── state ────────────────────────────────────────────────────────────────────

class StateData(BaseModel):
    status:         str
    bid:            Optional[float] = None
    ask:            Optional[float] = None
    buy_stop:       Optional[float] = None
    sell_stop:      Optional[float] = None
    direction:      Optional[str]   = None
    entry:          Optional[float] = None
    current_sl:     Optional[float] = None
    peak:           Optional[float] = None
    unrealised_pnl: Optional[float] = None
    bars_held:        int             = 0
    trailing:         bool            = False
    loss_streak:      int             = 0
    bars_since_close: int             = 0
    updated_at:       str             = ""


# ── trades ───────────────────────────────────────────────────────────────────

class TradeRow(BaseModel):
    id:          Optional[int]   = None
    direction:   Optional[str]   = None
    contracts:   Optional[int]   = None
    entry:       Optional[float] = None
    exit_price:  Optional[float] = None
    initial_sl:  Optional[float] = None
    peak:        Optional[float] = None
    reason:      Optional[str]   = None
    gross_pnl:   Optional[float] = None
    fee:         Optional[float] = None
    net_pnl:     Optional[float] = None
    opened_at:   Optional[str]   = None
    closed_at:   Optional[str]   = None


class TradeSummary(BaseModel):
    trades:        list[TradeRow]
    total_trades:  int
    wins:          int
    losses:        int
    win_rate_pct:  float
    total_net_pnl: float
    total_fees:    float
    profit_factor: Optional[float] = None


# ── balance ───────────────────────────────────────────────────────────────────

class BalancePoint(BaseModel):
    ts:      str
    balance: float
    equity:  Optional[float] = None


# ── config ────────────────────────────────────────────────────────────────────

class ConfigData(BaseModel):
    contracts:             int
    distance_pips:         float
    initial_sl_pips:       float
    trail_activation_pips: float
    trail_distance_pips:   float
    trail_step_pips:       float
    midpoint_bars:         int
    max_holding_bars:      int
    pending_expiry_bars:   int
    max_daily_loss_usd:    float
    emergency_multiplier:  float = 4.0
    cooldown_enabled:      bool  = True
    active_strategy:       str   = "V22-shad"
    updated_at:            str


class ConfigPatch(BaseModel):
    """All fields optional — only provided fields are updated."""
    contracts:             Optional[int]   = None
    distance_pips:         Optional[float] = None
    initial_sl_pips:       Optional[float] = None
    trail_activation_pips: Optional[float] = None
    trail_distance_pips:   Optional[float] = None
    trail_step_pips:       Optional[float] = None
    midpoint_bars:         Optional[int]   = None
    max_holding_bars:      Optional[int]   = None
    pending_expiry_bars:   Optional[int]   = None
    max_daily_loss_usd:    Optional[float] = None
    emergency_multiplier:  Optional[float] = None
    cooldown_enabled:      Optional[bool]  = None
    active_strategy:       Optional[str]   = None


# ── control ───────────────────────────────────────────────────────────────────

class ControlRequest(BaseModel):
    action: str   # "start" | "stop" | "flatten"


class ApiResponse(BaseModel):
    ok:      bool
    message: str = ""
