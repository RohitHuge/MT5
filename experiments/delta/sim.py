"""Bar-by-bar trade simulation for Delta instruments.

Models:
  * entry at signal bar close (market order)
  * intrabar exit check using each subsequent bar's high/low
  * both SL and TP touched in one bar -> SL wins (conservative)
  * taker fee charged on entry and exit (Delta perpetuals)
  * optional funding cost per 8h held (perpetuals only)

Position size is expressed in **contracts** (Delta `size`), where
1 contract = `contract_value` units of the underlying.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .strategy.ema_rsi import Signal


@dataclass
class Trade:
    direction: str
    entry_ts: int
    entry: float
    sl: float
    tp: float
    contracts: int
    exit_ts: int = 0
    exit_price: float = 0.0
    outcome: str = ""
    gross_pnl: float = 0.0
    fees: float = 0.0
    funding: float = 0.0
    net_pnl: float = 0.0
    bars_held: int = 0
    notional: float = 0.0
    risk_usd: float = 0.0


@dataclass
class SimConfig:
    contract_value: float = 0.001      # XAUTUSD: 1 contract = 0.001 XAUT
    taker_fee_rate: float = 0.0001     # 0.01%
    funding_rate_pct_8h: float = 0.005 # PERCENT per 8h (Delta reports 0.005 = 0.005%)
    risk_usd: float = 5.0              # USD risked per trade
    rr_target: float = 1.5
    max_holding_bars: int = 1440
    apply_funding: bool = True
    charge_funding_both_sides: bool = True  # False = only pay when funding is against us

    @property
    def funding_rate_8h(self) -> float:
        """Fraction per 8h (0.005% -> 0.00005)."""
        return self.funding_rate_pct_8h / 100.0


def position_size(entry: float, sl: float, cfg: SimConfig) -> tuple[int, float, float]:
    """Return (contracts, risk_usd_actual, notional)."""
    stop_distance = abs(entry - sl)
    if stop_distance <= 0:
        return 0, 0.0, 0.0
    per_contract_risk = stop_distance * cfg.contract_value
    contracts = int(cfg.risk_usd / per_contract_risk)
    if contracts < 1:
        return 0, 0.0, 0.0
    notional = contracts * cfg.contract_value * entry
    return contracts, contracts * per_contract_risk, notional


def simulate(
    bars: list[dict],
    signals: list[Signal],
    cfg: SimConfig,
    skip_while_open: bool = True,
) -> list[Trade]:
    """Replay signals against bars. One position at a time when skip_while_open."""
    if not bars:
        return []

    index_by_ts = {b["ts"]: i for i, b in enumerate(bars)}
    trades: list[Trade] = []
    busy_until = -1

    for sig in signals:
        start = index_by_ts.get(sig.ts)
        if start is None:
            continue
        if skip_while_open and start <= busy_until:
            continue

        contracts, risk_usd, notional = position_size(sig.entry, sig.sl, cfg)
        if contracts < 1:
            continue

        entry_fee = notional * cfg.taker_fee_rate
        trade = Trade(
            direction=sig.direction,
            entry_ts=sig.ts,
            entry=sig.entry,
            sl=sig.sl,
            tp=sig.tp,
            contracts=contracts,
            notional=notional,
            risk_usd=risk_usd,
        )

        is_buy = sig.direction == "BUY"

        for i in range(start + 1, min(start + 1 + cfg.max_holding_bars, len(bars))):
            bar = bars[i]
            hit_sl = bar["low"] <= sig.sl if is_buy else bar["high"] >= sig.sl
            hit_tp = bar["high"] >= sig.tp if is_buy else bar["low"] <= sig.tp

            if hit_sl and hit_tp:
                exit_price, outcome = sig.sl, "SL"      # conservative
            elif hit_sl:
                exit_price, outcome = sig.sl, "SL"
            elif hit_tp:
                exit_price, outcome = sig.tp, "TP"
            else:
                continue

            _close(trade, bar["ts"], exit_price, outcome, i - start, cfg, entry_fee)
            busy_until = i
            trades.append(trade)
            break
        else:
            last_i = min(start + cfg.max_holding_bars, len(bars) - 1)
            if last_i > start:
                bar = bars[last_i]
                _close(trade, bar["ts"], bar["close"], "TIMEOUT", last_i - start, cfg, entry_fee)
                busy_until = last_i
                trades.append(trade)

    return trades


def _close(
    trade: Trade,
    exit_ts: int,
    exit_price: float,
    outcome: str,
    bars_held: int,
    cfg: SimConfig,
    entry_fee: float,
) -> None:
    sign = 1.0 if trade.direction == "BUY" else -1.0
    units = trade.contracts * cfg.contract_value

    trade.exit_ts = exit_ts
    trade.exit_price = exit_price
    trade.outcome = outcome
    trade.bars_held = bars_held
    trade.gross_pnl = (exit_price - trade.entry) * sign * units

    exit_notional = trade.contracts * cfg.contract_value * exit_price
    exit_fee = exit_notional * cfg.taker_fee_rate
    trade.fees = entry_fee + exit_fee

    funding = 0.0
    if cfg.apply_funding and cfg.funding_rate_8h:
        # Delta reports funding_rate as a percent per 8h period.
        periods = bars_held / (8 * 60)
        rate = cfg.funding_rate_8h
        if cfg.charge_funding_both_sides:
            funding = trade.notional * rate * periods
        else:
            # Positive rate: longs pay, shorts receive (typical convention).
            sign_long = 1.0 if trade.direction == "BUY" else -1.0
            funding = trade.notional * rate * periods * sign_long
    trade.funding = funding

    trade.net_pnl = trade.gross_pnl - trade.fees - funding
