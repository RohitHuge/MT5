"""
EMA 9/21/50 + RSI14 Scalp Backtest — XAUTUSD 5m candles from Delta prod API

Strategy (ported directly from validated MT5 EMA scalp bot):
  BUY : EMA9 crosses above EMA21, close > EMA50, RSI14 > 55
  SELL: EMA9 crosses below EMA21, close < EMA50, RSI14 < 45
  SL  : swing low/high of last 4 closed bars - 1.5 pip buffer
  TP  : 1.5 × SL distance from entry
  Skip: 00:00–07:00 UTC (Tokyo/off-session) and 21:00–24:00 UTC

Day selection (web-verified):
  Trending day 1 : 2026-11-20  Gold hit 52-week low, strong sell-off, $80+ range
  Quiet day 1    : 2026-11-25  Pre-Thanksgiving, low US liquidity
  Quiet day 2    : 2026-11-28  Post-Thanksgiving (confirmed thin from tick data)
  Trending day 2 : 2026-12-03  Strong $116 rally confirmed (3637 to 3753)
"""
import datetime
import json
import os
import statistics
import time

import requests

# ── Config ────────────────────────────────────────────────────────────────────
def _weekday_dates(start: datetime.date, end: datetime.date) -> list[datetime.date]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:   # Mon-Fri only
            out.append(d)
        d += datetime.timedelta(days=1)
    return out

DATES = _weekday_dates(datetime.date(2026, 11, 17), datetime.date(2026, 12, 3))

SYMBOL        = "XAUTUSD"
RESOLUTION    = "5m"
BASE_URL      = "https://api.india.delta.exchange"
CACHE_DIR     = "analysis/cache"

CONTRACTS     = 50
CONTRACT_OZ   = 0.001
PIP           = 0.10          # $0.10 per pip
FEE_RATE      = 0.0001052     # ~$0.039 round-trip at 50c
SL_BUFFER_PIP = 1.5           # pips beyond swing high/low
SL_MAX_PIPS   = 50            # skip signal if swing SL would be wider than this
SWING_BARS    = 4             # bars to look back for swing SL
RR            = 1.5           # TP = RR × SL distance
SESSION_START = 7
SESSION_END   = 21

EMA_FAST   = 9
EMA_MID    = 21
EMA_SLOW   = 50
RSI_PERIOD = 14
RSI_BUY    = 55
RSI_SELL   = 45


# ── Fetch ─────────────────────────────────────────────────────────────────────

def fetch_candles(date: datetime.date) -> list[dict]:
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = os.path.join(CACHE_DIR, f"XAUTUSD_5m_{date}.json")
    if os.path.exists(cache):
        with open(cache) as f:
            return json.load(f)

    start_dt = datetime.datetime(date.year, date.month, date.day, tzinfo=datetime.timezone.utc)
    end_dt   = start_dt + datetime.timedelta(days=1)
    s, e     = int(start_dt.timestamp()), int(end_dt.timestamp())

    all_candles: list[dict] = []
    chunk_end = e
    while chunk_end > s:
        chunk_start = max(s, chunk_end - 3600 * 8)   # 8-hour chunks = 96 bars each
        resp = requests.get(
            f"{BASE_URL}/v2/history/candles",
            params={"symbol": SYMBOL, "resolution": RESOLUTION,
                    "start": chunk_start, "end": chunk_end},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json().get("result") or []
        if not data:
            break
        all_candles.extend(data)
        chunk_end = chunk_start
        time.sleep(0.3)

    seen, unique = set(), []
    for c in sorted(all_candles, key=lambda x: x["time"]):
        if c["time"] not in seen:
            seen.add(c["time"])
            unique.append(c)

    filtered = [c for c in unique if s <= c["time"] < e]
    if filtered:
        with open(cache, "w") as f:
            json.dump(filtered, f)
    return filtered


# ── Indicators ────────────────────────────────────────────────────────────────

def calc_ema(values: list[float], period: int) -> list[float | None]:
    k = 2.0 / (period + 1)
    result: list[float | None] = [None] * len(values)
    for i, v in enumerate(values):
        if i < period - 1:
            continue
        if i == period - 1:
            result[i] = statistics.mean(values[:period])
        else:
            result[i] = v * k + result[i - 1] * (1 - k)   # type: ignore[operator]
    return result


def calc_rsi(closes: list[float], period: int = 14) -> list[float | None]:
    result: list[float | None] = [None] * len(closes)
    if len(closes) < period + 1:
        return result

    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0))
        losses.append(max(-d, 0))

    # First avg
    avg_g = statistics.mean(gains[:period])
    avg_l = statistics.mean(losses[:period])
    result[period] = 100 - 100 / (1 + avg_g / avg_l) if avg_l else 100.0

    # Wilder smoothing
    for i in range(period + 1, len(closes)):
        g, l = gains[i - 1], losses[i - 1]
        avg_g = (avg_g * (period - 1) + g) / period
        avg_l = (avg_l * (period - 1) + l) / period
        result[i] = 100 - 100 / (1 + avg_g / avg_l) if avg_l else 100.0

    return result


# ── Backtest ──────────────────────────────────────────────────────────────────

def backtest_day(candles: list[dict]) -> dict:
    min_bars = EMA_SLOW + RSI_PERIOD + SWING_BARS + 2
    if len(candles) < min_bars:
        return {"trades": [], "signals_total": 0, "signals_filtered": 0}

    highs  = [c["high"]  for c in candles]
    lows   = [c["low"]   for c in candles]
    closes = [c["close"] for c in candles]
    opens  = [c["open"]  for c in candles]
    times  = [datetime.datetime.fromtimestamp(c["time"], tz=datetime.timezone.utc)
               for c in candles]

    ema9  = calc_ema(closes, EMA_FAST)
    ema21 = calc_ema(closes, EMA_MID)
    ema50 = calc_ema(closes, EMA_SLOW)
    rsi   = calc_rsi(closes, RSI_PERIOD)

    trades: list[dict] = []
    _filter_log: list[str] = []
    in_trade    = False
    trade_dir   = ""
    entry_price = 0.0
    sl_price    = 0.0
    tp_price    = 0.0
    entry_idx   = 0
    signals_total    = 0
    signals_filtered = 0

    for i in range(EMA_SLOW + RSI_PERIOD + SWING_BARS + 1, len(candles) - 1):
        hour = times[i].hour

        # ── Manage open trade ────────────────────────────────────────────────
        if in_trade:
            hi, lo = highs[i], lows[i]
            if trade_dir == "long":
                if lo <= sl_price:
                    exit_p, outcome = sl_price, "SL"
                elif hi >= tp_price:
                    exit_p, outcome = tp_price, "TP"
                else:
                    continue
            else:
                if hi >= sl_price:
                    exit_p, outcome = sl_price, "SL"
                elif lo <= tp_price:
                    exit_p, outcome = tp_price, "TP"
                else:
                    continue

            notional  = CONTRACTS * CONTRACT_OZ * entry_price
            fee       = notional * FEE_RATE * 2
            sign      = 1 if trade_dir == "long" else -1
            sl_dist   = abs(entry_price - sl_price)
            gross     = (exit_p - entry_price) * sign * CONTRACTS * CONTRACT_OZ
            net       = gross - fee

            trades.append({
                "dir": trade_dir, "entry": entry_price, "exit": exit_p,
                "sl": sl_price, "tp": tp_price,
                "sl_dist_pips": sl_dist / PIP,
                "tp_dist_pips": abs(tp_price - entry_price) / PIP,
                "outcome": outcome, "gross": gross, "fee": fee, "net": net,
                "entry_time": times[entry_idx], "exit_time": times[i],
                "bars": i - entry_idx,
                "rsi_at_entry": rsi[entry_idx],
            })
            in_trade = False
            continue

        # ── Session filter ───────────────────────────────────────────────────
        if not (SESSION_START <= hour < SESSION_END):
            continue

        # ── All indicators must be valid ─────────────────────────────────────
        if any(v is None for v in [ema9[i], ema9[i-1], ema21[i], ema21[i-1],
                                    ema50[i], rsi[i]]):
            continue

        # ── EMA crossover signals ────────────────────────────────────────────
        cross_up   = ema9[i-1] <= ema21[i-1] and ema9[i] > ema21[i]
        cross_down = ema9[i-1] >= ema21[i-1] and ema9[i] < ema21[i]

        signal = None
        if cross_up   and closes[i] > ema50[i] and rsi[i] > RSI_BUY:
            signal = "long"
        elif cross_down and closes[i] < ema50[i] and rsi[i] < RSI_SELL:
            signal = "short"

        if cross_up or cross_down:
            signals_total += 1
            # Debug: show why each cross was filtered
            if signal is None:
                reasons = []
                if cross_up:
                    if closes[i] <= ema50[i]:  reasons.append(f"close({closes[i]:.2f})<=EMA50({ema50[i]:.2f})")
                    if rsi[i] <= RSI_BUY:      reasons.append(f"RSI({rsi[i]:.0f})<={RSI_BUY}")
                else:
                    if closes[i] >= ema50[i]:  reasons.append(f"close({closes[i]:.2f})>=EMA50({ema50[i]:.2f})")
                    if rsi[i] >= RSI_SELL:     reasons.append(f"RSI({rsi[i]:.0f})>={RSI_SELL}")
                _filter_log.append(f"    {times[i].strftime('%H:%M')} {'BUY' if cross_up else 'SEL'}"
                                   f" filtered: {', '.join(reasons) or 'SL-too-wide'}")
                signals_filtered += 1

        if signal is None:
            continue

        # ── Swing SL ─────────────────────────────────────────────────────────
        swing_window_lo = lows[i - SWING_BARS: i]
        swing_window_hi = highs[i - SWING_BARS: i]
        buf = SL_BUFFER_PIP * PIP

        entry_price = opens[i + 1]

        if signal == "long":
            sl_price = min(swing_window_lo) - buf
            sl_dist  = entry_price - sl_price
            if sl_dist <= 0 or sl_dist / PIP > SL_MAX_PIPS:
                signals_filtered += 1
                continue
            tp_price = entry_price + RR * sl_dist
        else:
            sl_price = max(swing_window_hi) + buf
            sl_dist  = sl_price - entry_price
            if sl_dist <= 0 or sl_dist / PIP > SL_MAX_PIPS:
                signals_filtered += 1
                continue
            tp_price = entry_price - RR * sl_dist

        in_trade  = True
        trade_dir = signal
        entry_idx = i + 1

    return {
        "trades":           trades,
        "signals_total":    signals_total,
        "signals_filtered": signals_filtered,
        "filter_log":       _filter_log,
    }


# ── Report ────────────────────────────────────────────────────────────────────

def print_day(date: datetime.date, candles: list[dict], result: dict) -> dict:
    trades = result["trades"]
    day_range_pip = 0.0
    open_price = close_price = 0.0

    if candles:
        day_range_pip = (max(c["high"] for c in candles) -
                         min(c["low"]  for c in candles)) / PIP
        open_price  = candles[0]["open"]
        close_price = candles[-1]["close"]

    wins   = [t for t in trades if t["outcome"] == "TP"]
    losses = [t for t in trades if t["outcome"] == "SL"]
    net    = sum(t["net"] for t in trades)
    wr     = len(wins) / len(trades) * 100 if trades else 0

    print(f"\n  {date}  range={day_range_pip:.0f}pip  "
          f"open={open_price:.2f}  close={close_price:.2f}")
    print(f"  EMA crosses: {result['signals_total']}  "
          f"filtered: {result['signals_filtered']}  traded: {len(trades)}")

    if not trades:
        print("  -- no trades")
        return {"date": date, "trades": 0, "wins": 0,
                "losses": 0, "wr": 0, "net": 0, "range_pip": day_range_pip}

    print(f"  W/L: {len(wins)}/{len(losses)}  WR: {wr:.0f}%  Net: ${net:+.4f}")
    print()
    print(f"  {'#':>2}  {'Time':>5}  {'Dir':>5}  {'Entry':>7}  "
          f"{'SL':>7}  {'TP':>7}  {'SLpip':>6}  {'Res':>4}  "
          f"{'RSI':>5}  {'Net':>7}")
    print(f"  {'-'*72}")

    for n, t in enumerate(trades, 1):
        flag = "W" if t["outcome"] == "TP" else "L"
        rsi_str = f"{t['rsi_at_entry']:.0f}" if t["rsi_at_entry"] else "--"
        print(f"  {n:>2}  {t['entry_time'].strftime('%H:%M'):>5}  "
              f"{'BUY' if t['dir'] == 'long' else 'SEL':>5}  "
              f"{t['entry']:>7.2f}  {t['sl']:>7.2f}  {t['tp']:>7.2f}  "
              f"{t['sl_dist_pips']:>6.1f}  "
              f"{flag}{t['outcome']:>3}  {rsi_str:>5}  "
              f"${t['net']:>+6.4f}")

    return {"date": date, "trades": len(trades),
            "wins": len(wins), "losses": len(losses), "wr": wr,
            "net": net, "range_pip": day_range_pip}


def print_summary(summaries: list[dict]) -> None:
    pnl_per_pip  = CONTRACTS * CONTRACT_OZ
    fee_at_mid   = CONTRACTS * CONTRACT_OZ * 3650 * FEE_RATE * 2

    print(f"\n{'='*72}")
    print(f"  EMA 9/21/50 + RSI14 SCALP  |  XAUTUSD 5m  |  RR={RR}  |  "
          f"{CONTRACTS} contracts")
    print(f"  SL: swing {SWING_BARS}-bar +/-{SL_BUFFER_PIP}pip max={SL_MAX_PIPS}pip  |  "
          f"TP: {RR}x SL  |  Session: {SESSION_START}:00-{SESSION_END}:00 UTC")
    print(f"{'='*72}")
    print(f"  {'Date':>10}  {'Range':>6}  {'Tr':>3}  {'W':>3}  {'L':>3}  "
          f"{'WR%':>5}  {'Net':>8}  {'Cumul':>9}")
    print(f"  {'-'*62}")

    total_t = total_w = total_l = 0
    total_net = 0.0
    cumulative = 0.0

    for s in summaries:
        rng = f"{s['range_pip']:.0f}p"
        wr  = f"{s['wr']:.0f}%" if s["trades"] else "  --"
        net = f"${s['net']:+.4f}" if s["trades"] else "    --  "
        cumulative += s["net"]
        cum_str = f"${cumulative:+.4f}" if s["trades"] or cumulative != 0 else "    --  "
        marker = " <" if s["trades"] > 0 else ""
        print(f"  {str(s['date']):>10}  {rng:>6}  {s['trades']:>3}  "
              f"{s['wins']:>3}  {s['losses']:>3}  "
              f"{wr:>5}  {net:>8}  {cum_str:>9}{marker}")
        total_t   += s["trades"]
        total_w   += s["wins"]
        total_l   += s["losses"]
        total_net += s["net"]

    all_wr = total_w / total_t * 100 if total_t else 0
    print(f"  {'-'*62}")
    print(f"  {'TOTAL':>10}  {'':>6}  {total_t:>3}  {total_w:>3}  "
          f"{total_l:>3}  {all_wr:.0f}%  ${total_net:+.4f}")

    # Annualized projection (rough)
    days_with_trades = sum(1 for s in summaries if s["trades"] > 0)
    total_days       = len(summaries)
    if days_with_trades and total_days:
        avg_per_day = total_net / total_days
        print(f"\n  Avg net/day: ${avg_per_day:+.4f}  "
              f"({days_with_trades}/{total_days} active days)")
        print(f"  Projected 20-day month: ${avg_per_day * 20:+.4f} at {CONTRACTS}c")
        print(f"  Projected 20-day month: ${avg_per_day * 20 * 3:+.4f} at {CONTRACTS*3}c")

    print(f"\n  FEE ~${fee_at_mid:.4f}/trade at $3650 Gold")
    be_pips = fee_at_mid / pnl_per_pip
    print(f"  Break-even: {be_pips:.1f} pips/trade (both sides)")
    print(f"  PnL per pip: ${pnl_per_pip:.4f} at {CONTRACTS}c  |  "
          f"${pnl_per_pip*3:.4f} at {CONTRACTS*3}c")
    print(f"{'='*72}\n")


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print(f"\nEMA 9/21/50 + RSI14 Scalp Backtest  |  XAUTUSD 5m  |  "
          f"Nov 17 - Dec 3 2026\n")

    summaries = []
    print("Fetching 5m candles...")
    for date in DATES:
        print(f"  {date}...", end=" ", flush=True)
        try:
            candles = fetch_candles(date)
            print(f"{len(candles)} bars")
        except Exception as exc:
            print(f"FAILED: {exc}")
            candles = []

        result  = backtest_day(candles) if candles else {
            "trades": [], "signals_total": 0, "signals_filtered": 0, "filter_log": []
        }
        summary = print_day(date, candles, result)
        summaries.append(summary)

    print_summary(summaries)
