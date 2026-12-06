"""
CCI Mean-Reversion Backtest — XAUTUSD 1m candles from Delta (prod public API)
Runs across multiple days and prints per-day + summary report.

Strategy:
  Signal : CCI(14) crosses back inside +/-100 band + confirming bar direction
  Filter : ADX(14) < ADX_THRESH  (skip when market is trending)
  Session: 07:00–21:00 UTC only
  Entry  : market order at NEXT bar's open (bar-close signal, no latency issue)
  Exit   : fixed TP / SL in pips
"""
import datetime
import json
import os
import statistics
import time

import requests

# ── Strategy config ───────────────────────────────────────────────────────────
DATES = [
    datetime.date(2026, 11, 28),
    datetime.date(2026, 12,  1),
    datetime.date(2026, 12,  2),
    datetime.date(2026, 12,  3),
    datetime.date(2026, 12,  4),
]

SYMBOL        = "XAUTUSD"
BASE_URL      = "https://api.india.delta.exchange"
CACHE_DIR     = "analysis/cache"

CONTRACTS     = 50
CONTRACT_OZ   = 0.001
PIP           = 0.10          # $0.10 per pip on XAUUSD
FEE_RATE      = 0.0001052     # 0.01052% taker per side (~$0.039 round-trip at 50c)

CCI_PERIOD    = 14
RANGE_BARS    = 30            # look-back window for trend/range detection (30 mins)
RANGE_THRESH  = 25            # if price moved > this many pips in last RANGE_BARS → skip (trending)
TP_PIPS       = 35
SL_PIPS       = 10
SESSION_START = 7
SESSION_END   = 21


# ── Fetch ─────────────────────────────────────────────────────────────────────

def fetch_candles(date: datetime.date) -> list[dict]:
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = os.path.join(CACHE_DIR, f"XAUTUSD_1m_{date}.json")

    if os.path.exists(cache):
        with open(cache) as f:
            return json.load(f)

    start_dt = datetime.datetime(date.year, date.month, date.day, tzinfo=datetime.timezone.utc)
    end_dt   = start_dt + datetime.timedelta(days=1)
    s, e     = int(start_dt.timestamp()), int(end_dt.timestamp())

    all_candles: list[dict] = []
    chunk_end = e
    while chunk_end > s:
        chunk_start = max(s, chunk_end - 3600 * 4)
        resp = requests.get(
            f"{BASE_URL}/v2/history/candles",
            params={"symbol": SYMBOL, "resolution": "1m",
                    "start": chunk_start, "end": chunk_end},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json().get("result") or []
        if not data:
            break
        all_candles.extend(data)
        chunk_end = chunk_start
        time.sleep(0.25)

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

def calc_range_disp(closes: list[float], bars: int) -> list[float | None]:
    """30-bar price displacement: abs(close[i] - close[i-bars]) in pips.
    High value = trending. Low value = ranging."""
    result: list[float | None] = [None] * len(closes)
    for i in range(bars, len(closes)):
        result[i] = abs(closes[i] - closes[i - bars]) / PIP
    return result


def calc_cci(highs: list[float], lows: list[float], closes: list[float],
             period: int = 14) -> list[float | None]:
    tps = [(h + l + c) / 3 for h, l, c in zip(highs, lows, closes)]
    result: list[float | None] = []
    for i in range(len(tps)):
        if i < period - 1:
            result.append(None)
            continue
        window = tps[i - period + 1: i + 1]
        sma    = statistics.mean(window)
        md     = statistics.mean(abs(tp - sma) for tp in window)
        result.append((tps[i] - sma) / (0.015 * md) if md else 0.0)
    return result


# ── Backtest ──────────────────────────────────────────────────────────────────

def backtest_day(candles: list[dict]) -> dict:
    if len(candles) < RANGE_BARS + CCI_PERIOD + 10:
        return {"trades": [], "skipped": "not enough candles"}

    highs  = [c["high"]  for c in candles]
    lows   = [c["low"]   for c in candles]
    closes = [c["close"] for c in candles]
    opens  = [c["open"]  for c in candles]
    times  = [datetime.datetime.fromtimestamp(c["time"], tz=datetime.timezone.utc)
               for c in candles]

    cci_vals  = calc_cci(highs, lows, closes, CCI_PERIOD)
    disp_vals = calc_range_disp(closes, RANGE_BARS)

    trades: list[dict] = []
    in_trade    = False
    trade_dir   = ""
    entry_price = 0.0
    entry_idx   = 0
    adx_blocked = 0   # signals blocked by range/trend filter

    for i in range(RANGE_BARS + CCI_PERIOD + 2, len(candles) - 1):
        hour = times[i].hour

        # ── Manage open trade ────────────────────────────────────────────────
        if in_trade:
            hi, lo = highs[i], lows[i]
            tp_dist, sl_dist = TP_PIPS * PIP, SL_PIPS * PIP

            if trade_dir == "long":
                if lo <= entry_price - sl_dist:
                    exit_p, outcome = entry_price - sl_dist, "SL"
                elif hi >= entry_price + tp_dist:
                    exit_p, outcome = entry_price + tp_dist, "TP"
                else:
                    continue
            else:
                if hi >= entry_price + sl_dist:
                    exit_p, outcome = entry_price + sl_dist, "SL"
                elif lo <= entry_price - tp_dist:
                    exit_p, outcome = entry_price - tp_dist, "TP"
                else:
                    continue

            notional = CONTRACTS * CONTRACT_OZ * entry_price
            fee      = notional * FEE_RATE * 2
            sign     = 1 if trade_dir == "long" else -1
            gross    = (exit_p - entry_price) * sign * CONTRACTS * CONTRACT_OZ
            net      = gross - fee

            trades.append({
                "dir": trade_dir, "entry": entry_price, "exit": exit_p,
                "outcome": outcome, "gross": gross, "fee": fee, "net": net,
                "entry_time": times[entry_idx], "exit_time": times[i],
                "bars": i - entry_idx,
                "disp_at_entry": disp_vals[entry_idx],
            })
            in_trade = False
            continue

        # ── Session filter ───────────────────────────────────────────────────
        if not (SESSION_START <= hour < SESSION_END):
            continue

        # ── Trend filter: 30-bar price displacement ──────────────────────────
        disp = disp_vals[i]
        if disp is None or disp > RANGE_THRESH:
            if disp is not None:
                adx_blocked += 1
            continue

        # ── CCI signal ───────────────────────────────────────────────────────
        prev_cci, curr_cci = cci_vals[i - 1], cci_vals[i]
        if prev_cci is None or curr_cci is None:
            continue

        bar_bearish = closes[i] < opens[i]
        bar_bullish = closes[i] > opens[i]

        signal = None
        if prev_cci > 100 and curr_cci <= 100 and bar_bearish:
            signal = "short"
        elif prev_cci < -100 and curr_cci >= -100 and bar_bullish:
            signal = "long"

        if signal is None:
            continue

        entry_price = opens[i + 1]
        in_trade    = True
        trade_dir   = signal
        entry_idx   = i + 1

    return {"trades": trades, "adx_blocked": adx_blocked}


# ── Report helpers ────────────────────────────────────────────────────────────

def day_summary(date: datetime.date, candles: list[dict], result: dict) -> dict:
    trades = result.get("trades", [])
    if not candles:
        return {"date": date, "candles": 0, "trades": 0, "wins": 0, "losses": 0,
                "win_pct": 0, "net": 0, "adx_blocked": 0,
                "day_range": 0, "note": "no data"}

    day_range = max(c["high"] for c in candles) - min(c["low"] for c in candles)
    wins      = sum(1 for t in trades if t["outcome"] == "TP")
    losses    = sum(1 for t in trades if t["outcome"] == "SL")
    total_net = sum(t["net"] for t in trades)
    win_pct   = wins / len(trades) * 100 if trades else 0

    return {
        "date":        date,
        "candles":     len(candles),
        "trades":      len(trades),
        "wins":        wins,
        "losses":      losses,
        "win_pct":     win_pct,
        "net":         total_net,
        "adx_blocked": result.get("adx_blocked", 0),
        "day_range":   day_range,
        "note":        "",
    }


def print_day_detail(date: datetime.date, candles: list[dict], result: dict) -> None:
    trades = result.get("trades", [])
    s      = day_summary(date, candles, result)

    print(f"\n  --- {date}  ({s['candles']} candles,  day range {s['day_range']:.0f} pips / {s['day_range']/PIP:.0f}pip)")
    if not trades:
        print(f"      No trades (ADX blocked {s['adx_blocked']} signals)")
        return

    print(f"      Trades: {s['trades']}  W/L={s['wins']}/{s['losses']}  "
          f"WR={s['win_pct']:.0f}%  Net=${s['net']:+.4f}  "
          f"ADX-blocked={s['adx_blocked']}")

    running = 0.0
    print(f"      {'#':>2}  {'Time':>5}  {'Dir':>5}  {'Entry':>7}  {'Exit':>7}  "
          f"{'Res':>4}  {'ADX':>5}  {'Net':>7}  {'Run':>8}")
    for n, t in enumerate(trades, 1):
        running += t["net"]
        flag = "W" if t["outcome"] == "TP" else "L"
        disp_str = f"{t['disp_at_entry']:.1f}p" if t["disp_at_entry"] else "  --"
        print(f"      {n:>2}  {t['entry_time'].strftime('%H:%M'):>5}  "
              f"{'BUY' if t['dir'] == 'long' else 'SEL':>5}  "
              f"{t['entry']:>7.2f}  {t['exit']:>7.2f}  "
              f"{flag}{t['outcome']:>3}  {disp_str:>6}  "
              f"${t['net']:>+6.4f}  ${running:>+7.4f}")


def print_summary_table(summaries: list[dict]) -> None:
    print(f"\n{'='*72}")
    print(f"  MULTI-DAY SUMMARY   CCI({CCI_PERIOD}) + RangeDisp({RANGE_BARS}bar)<{RANGE_THRESH}pip   "
          f"TP={TP_PIPS}pip  SL={SL_PIPS}pip")
    print(f"{'='*72}")
    print(f"  {'Date':>10}  {'Range':>6}  {'Tr':>3}  {'W':>3}  {'L':>3}  "
          f"{'WR%':>5}  {'Net':>8}  {'ADXblk':>7}")
    print(f"  {'-'*62}")

    total_trades = total_wins = total_losses = 0
    total_net    = 0.0

    for s in summaries:
        rng = f"{s['day_range']/PIP:.0f}p" if s["day_range"] else "  --"
        win_str = f"{s['win_pct']:.0f}%" if s["trades"] else "  --"
        net_str = f"${s['net']:+.4f}" if s["trades"] else "  --"
        note = f"  {s['note']}" if s["note"] else ""
        print(f"  {str(s['date']):>10}  {rng:>6}  {s['trades']:>3}  "
              f"{s['wins']:>3}  {s['losses']:>3}  {win_str:>5}  "
              f"{net_str:>8}  {s['adx_blocked']:>7}{note}")
        total_trades += s["trades"]
        total_wins   += s["wins"]
        total_losses += s["losses"]
        total_net    += s["net"]

    print(f"  {'-'*62}")
    all_wr = total_wins / total_trades * 100 if total_trades else 0
    print(f"  {'TOTAL':>10}  {'':>6}  {total_trades:>3}  "
          f"{total_wins:>3}  {total_losses:>3}  {all_wr:.0f}%  "
          f"${total_net:+.4f}")

    pnl_per_pip    = CONTRACTS * CONTRACT_OZ
    fee_at_mid     = CONTRACTS * CONTRACT_OZ * 3700 * FEE_RATE * 2
    be_pips        = fee_at_mid / pnl_per_pip
    net_win_pips   = TP_PIPS - be_pips
    net_loss_pips  = SL_PIPS + be_pips
    be_wr          = net_loss_pips / (net_loss_pips + net_win_pips) * 100

    print(f"\n  FEE ~${fee_at_mid:.4f}/trade  |  Break-even WR: {be_wr:.0f}%")
    print(f"  Net win: +{net_win_pips:.1f} pips  |  Net loss: -{net_loss_pips:.1f} pips")
    print(f"{'='*72}\n")


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print(f"\nCCI Mean-Reversion Backtest  |  {SYMBOL} 1m  |  "
          f"CCI({CCI_PERIOD}) + RangeDisp({RANGE_BARS})<{RANGE_THRESH}pip  |  "
          f"TP={TP_PIPS}p SL={SL_PIPS}p\n")

    all_candles_by_date: dict[datetime.date, list[dict]] = {}
    all_results: dict[datetime.date, dict] = {}

    for date in DATES:
        print(f"Fetching {date}...", end=" ", flush=True)
        try:
            candles = fetch_candles(date)
            print(f"{len(candles)} candles")
        except Exception as exc:
            print(f"FAILED: {exc}")
            candles = []
        all_candles_by_date[date] = candles
        all_results[date] = backtest_day(candles) if candles else {"trades": [], "adx_blocked": 0}

    # Per-day detail
    print(f"\n{'='*72}")
    print(f"  DAILY DETAIL")
    for date in DATES:
        print_day_detail(date, all_candles_by_date[date], all_results[date])

    # Summary table
    summaries = [
        day_summary(d, all_candles_by_date[d], all_results[d])
        for d in DATES
    ]
    print_summary_table(summaries)
