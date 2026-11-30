"""EMA 9/21/50 + RSI 14 scalping strategy, ported from the MT5 implementation.

Rules (identical to services/strategy-ema-scalp):
    BUY  : EMA9 crosses above EMA21, close > EMA50, RSI > rsi_min_buy
    SELL : EMA9 crosses below EMA21, close < EMA50, RSI < rsi_max_sell
    SL   : swing low/high of the last `sl_swing_bars` bars +/- buffer
    TP   : entry +/- (SL distance * rr_target)

Pure functions only — no network, no clock, no exchange. This keeps it
reusable for backtests, dry-run, and live.
"""
from __future__ import annotations

from dataclasses import dataclass

EMA_FAST = 9
EMA_SLOW = 21
EMA_TREND = 50
RSI_PERIOD = 14
WARMUP = EMA_TREND + RSI_PERIOD  # 64 bars before a signal is possible


@dataclass
class Signal:
    ts: int
    direction: str
    entry: float
    sl: float
    tp: float
    rsi: float
    ema9: float
    ema21: float
    ema50: float


def _ema_step(prev: float, price: float, k: float) -> float:
    return price * k + prev * (1.0 - k)


def atr(bars: list[dict], period: int = 14) -> list[float | None]:
    """Simple ATR (Wilder). Returns None for bars before the period is ready."""
    out: list[float | None] = []
    trs: list[float] = []
    for i, b in enumerate(bars):
        if i == 0:
            trs.append(b["high"] - b["low"])
            out.append(None)
            continue
        prev_close = bars[i - 1]["close"]
        tr = max(
            b["high"] - b["low"],
            abs(b["high"] - prev_close),
            abs(b["low"] - prev_close),
        )
        trs.append(tr)
        if i < period:
            out.append(None)
        elif i == period:
            out.append(sum(trs[-period:]) / period)
        else:
            prev_atr = out[-1] or (sum(trs[:period]) / period)
            out.append((prev_atr * (period - 1) + tr) / period)
    return out


def detect_signals(
    bars: list[dict],
    point: float,
    sl_swing_bars: int = 4,
    sl_buffer_points: float = 15,
    rsi_min_buy: float = 55.0,
    rsi_max_sell: float = 45.0,
    rr_target: float = 1.5,
    min_atr_points: float = 0.0,
    atr_period: int = 14,
) -> list[Signal]:
    """Return every crossover signal in the bar series.

    Bars must be oldest-first dicts with open/high/low/close/ts.

    min_atr_points > 0 enables a volatility gate: signals whose bar range
    (ATR) is below the threshold are skipped, mirroring OCO's min_atr_pips.
    """
    if len(bars) < WARMUP + 1:
        return []

    atrs = atr(bars, atr_period) if min_atr_points > 0 else None

    k9 = 2.0 / (EMA_FAST + 1)
    k21 = 2.0 / (EMA_SLOW + 1)
    k50 = 2.0 / (EMA_TREND + 1)

    # Seed EMAs with simple averages of the first N closes.
    ema9 = sum(b["close"] for b in bars[:EMA_FAST]) / EMA_FAST
    ema21 = sum(b["close"] for b in bars[:EMA_SLOW]) / EMA_SLOW
    ema50 = sum(b["close"] for b in bars[:EMA_TREND]) / EMA_TREND

    for b in bars[EMA_FAST:EMA_TREND]:
        ema9 = _ema_step(ema9, b["close"], k9)
    for b in bars[EMA_SLOW:EMA_TREND]:
        ema21 = _ema_step(ema21, b["close"], k21)

    # Seed RSI from the first RSI_PERIOD deltas, then Wilder-smooth.
    seed_end = EMA_TREND + RSI_PERIOD
    deltas = [bars[j]["close"] - bars[j - 1]["close"] for j in range(EMA_TREND, seed_end)]
    avg_gain = sum(max(d, 0.0) for d in deltas) / RSI_PERIOD
    avg_loss = sum(abs(min(d, 0.0)) for d in deltas) / RSI_PERIOD

    for b in bars[EMA_TREND:seed_end]:
        ema9 = _ema_step(ema9, b["close"], k9)
        ema21 = _ema_step(ema21, b["close"], k21)
        ema50 = _ema_step(ema50, b["close"], k50)

    prev_above = ema9 > ema21
    prev_close = bars[WARMUP - 1]["close"]
    buf = sl_buffer_points * point

    out: list[Signal] = []

    for i in range(WARMUP, len(bars)):
        bar = bars[i]
        ema9 = _ema_step(ema9, bar["close"], k9)
        ema21 = _ema_step(ema21, bar["close"], k21)
        ema50 = _ema_step(ema50, bar["close"], k50)

        delta = bar["close"] - prev_close
        avg_gain = (avg_gain * (RSI_PERIOD - 1) + max(delta, 0.0)) / RSI_PERIOD
        avg_loss = (avg_loss * (RSI_PERIOD - 1) + abs(min(delta, 0.0))) / RSI_PERIOD
        rsi = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss) if avg_loss > 0.0 else 100.0
        prev_close = bar["close"]

        curr_above = ema9 > ema21
        if curr_above != prev_above:
            look_back = max(0, i - sl_swing_bars + 1)
            entry = bar["close"]

            if atrs is not None:
                a = atrs[i]
                if a is None or (a / point) < min_atr_points:
                    prev_above = curr_above
                    continue

            if curr_above and entry > ema50 and rsi > rsi_min_buy:
                swing_low = min(b["low"] for b in bars[look_back:i + 1])
                sl = swing_low - buf
                dist = entry - sl
                if dist > point:
                    out.append(Signal(
                        bar["ts"], "BUY", entry, sl, entry + dist * rr_target,
                        rsi, ema9, ema21, ema50,
                    ))
            elif (not curr_above) and entry < ema50 and rsi < rsi_max_sell:
                swing_high = max(b["high"] for b in bars[look_back:i + 1])
                sl = swing_high + buf
                dist = sl - entry
                if dist > point:
                    out.append(Signal(
                        bar["ts"], "SELL", entry, sl, entry - dist * rr_target,
                        rsi, ema9, ema21, ema50,
                    ))

        prev_above = curr_above

    return out
