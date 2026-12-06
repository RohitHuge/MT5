"""
EMA 9/21/50 + RSI14 Parameter Sweep — XAUTUSD 5m  Nov 17 – Dec 3 2026
Tests combinations of RSI thresholds and SL_MAX_PIPS to find the
best parameter set for trade frequency + profitability.
"""
import datetime, json, os, statistics, itertools

SYMBOL = "XAUTUSD"; BASE_URL = "https://api.india.delta.exchange"
CACHE_DIR = "analysis/cache"; PIP = 0.10
CONTRACTS = 50; CONTRACT_OZ = 0.001; FEE_RATE = 0.0001052
SL_BUFFER_PIP = 1.5; SWING_BARS = 4; RR = 1.5
SESSION_START = 7; SESSION_END = 21
EMA_FAST = 9; EMA_MID = 21; EMA_SLOW = 50; RSI_PERIOD = 14

def _weekday_dates(start, end):
    out, d = [], start
    while d <= end:
        if d.weekday() < 5: out.append(d)
        d += datetime.timedelta(days=1)
    return out

DATES = _weekday_dates(datetime.date(2026, 11, 17), datetime.date(2026, 12, 3))

# Parameter grid
RSI_BUY_VALUES  = [55, 54, 53, 52, 50]
RSI_SELL_VALUES = [45, 46, 47, 48, 50]
SL_MAX_VALUES   = [50, 70, 100]
# Keep RSI buy/sell symmetric around 50 (buy threshold = 100 - sell threshold)
# so (55/45), (54/46), (53/47), (52/48), (50/50)
PARAM_GRID = list(zip(RSI_BUY_VALUES, RSI_SELL_VALUES))

# ── Indicators ────────────────────────────────────────────────────────────────

def calc_ema(values, period):
    k = 2.0 / (period + 1); result = [None] * len(values)
    for i, v in enumerate(values):
        if i < period - 1: continue
        if i == period - 1: result[i] = statistics.mean(values[:period])
        else: result[i] = v * k + result[i-1] * (1-k)
    return result

def calc_rsi(closes, period=14):
    result = [None] * len(closes)
    if len(closes) < period + 1: return result
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i-1]; gains.append(max(d, 0)); losses.append(max(-d, 0))
    avg_g = statistics.mean(gains[:period]); avg_l = statistics.mean(losses[:period])
    result[period] = 100 - 100/(1+avg_g/avg_l) if avg_l else 100.0
    for i in range(period+1, len(closes)):
        g, l = gains[i-1], losses[i-1]
        avg_g = (avg_g*(period-1)+g)/period; avg_l = (avg_l*(period-1)+l)/period
        result[i] = 100 - 100/(1+avg_g/avg_l) if avg_l else 100.0
    return result

# ── Backtest ──────────────────────────────────────────────────────────────────

def backtest_day(candles, rsi_buy, rsi_sell, sl_max_pips):
    min_bars = EMA_SLOW + RSI_PERIOD + SWING_BARS + 2
    if len(candles) < min_bars:
        return []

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

    trades = []; in_trade = False
    trade_dir = ""; entry_price = sl_price = tp_price = 0.0; entry_idx = 0

    for i in range(EMA_SLOW+RSI_PERIOD+SWING_BARS+1, len(candles)-1):
        hour = times[i].hour
        if in_trade:
            hi, lo = highs[i], lows[i]
            if trade_dir == "long":
                if lo <= sl_price: exit_p, outcome = sl_price, "SL"
                elif hi >= tp_price: exit_p, outcome = tp_price, "TP"
                else: continue
            else:
                if hi >= sl_price: exit_p, outcome = sl_price, "SL"
                elif lo <= tp_price: exit_p, outcome = tp_price, "TP"
                else: continue
            notional = CONTRACTS * CONTRACT_OZ * entry_price
            fee = notional * FEE_RATE * 2
            sign = 1 if trade_dir == "long" else -1
            gross = (exit_p - entry_price) * sign * CONTRACTS * CONTRACT_OZ
            trades.append({"outcome": outcome, "gross": gross, "fee": fee,
                           "net": gross - fee,
                           "sl_pips": abs(entry_price - sl_price) / PIP,
                           "tp_pips": abs(tp_price - entry_price) / PIP,
                           "date": times[entry_idx].date()})
            in_trade = False; continue

        if not (SESSION_START <= hour < SESSION_END): continue
        if any(v is None for v in [ema9[i], ema9[i-1], ema21[i], ema21[i-1], ema50[i], rsi[i]]): continue

        cross_up   = ema9[i-1] <= ema21[i-1] and ema9[i] > ema21[i]
        cross_down = ema9[i-1] >= ema21[i-1] and ema9[i] < ema21[i]
        signal = None
        if cross_up   and closes[i] > ema50[i] and rsi[i] > rsi_buy:  signal = "long"
        elif cross_down and closes[i] < ema50[i] and rsi[i] < rsi_sell: signal = "short"
        if signal is None: continue

        swing_lo = lows[i-SWING_BARS:i]; swing_hi = highs[i-SWING_BARS:i]
        buf = SL_BUFFER_PIP * PIP
        entry_price = opens[i+1]
        if signal == "long":
            sl_price = min(swing_lo) - buf; sl_dist = entry_price - sl_price
            if sl_dist <= 0 or sl_dist/PIP > sl_max_pips: continue
            tp_price = entry_price + RR * sl_dist
        else:
            sl_price = max(swing_hi) + buf; sl_dist = sl_price - entry_price
            if sl_dist <= 0 or sl_dist/PIP > sl_max_pips: continue
            tp_price = entry_price - RR * sl_dist

        in_trade = True; trade_dir = signal; entry_idx = i+1

    return trades

# ── Load all candles once ─────────────────────────────────────────────────────

print("Loading cached 5m candles...")
all_candles: dict[datetime.date, list] = {}
for date in DATES:
    cache = os.path.join(CACHE_DIR, f"XAUTUSD_5m_{date}.json")
    if os.path.exists(cache):
        with open(cache) as f:
            all_candles[date] = json.load(f)
    else:
        print(f"  WARNING: no cache for {date} — run backtest_ema.py first to fetch")
        all_candles[date] = []

# ── Run sweep ─────────────────────────────────────────────────────────────────

results = []
for (rsi_buy, rsi_sell), sl_max in itertools.product(PARAM_GRID, SL_MAX_VALUES):
    all_trades = []
    for date in DATES:
        candles = all_candles.get(date, [])
        if candles:
            all_trades.extend(backtest_day(candles, rsi_buy, rsi_sell, sl_max))

    wins   = [t for t in all_trades if t["outcome"] == "TP"]
    losses = [t for t in all_trades if t["outcome"] == "SL"]
    n      = len(all_trades)
    net    = sum(t["net"] for t in all_trades)
    wr     = len(wins)/n*100 if n else 0

    # Break-even WR for this config
    if all_trades:
        avg_sl = statistics.mean(t["sl_pips"] for t in all_trades)
        avg_tp = statistics.mean(t["tp_pips"] for t in all_trades)
        fee_avg = statistics.mean(t["fee"] for t in all_trades)
        pnl_per_pip = CONTRACTS * CONTRACT_OZ
        net_win  = avg_tp * pnl_per_pip - fee_avg
        net_loss = avg_sl * pnl_per_pip + fee_avg
        be_wr = net_loss / (net_win + net_loss) * 100 if (net_win + net_loss) > 0 else 0
    else:
        avg_sl = avg_tp = be_wr = 0

    results.append({
        "rsi_buy": rsi_buy, "rsi_sell": rsi_sell, "sl_max": sl_max,
        "trades": n, "wins": len(wins), "losses": len(losses),
        "wr": wr, "net": net, "avg_sl": avg_sl, "avg_tp": avg_tp, "be_wr": be_wr,
    })

results.sort(key=lambda r: (-r["trades"], -r["net"]))

# ── Print report ──────────────────────────────────────────────────────────────

print(f"\n{'='*88}")
print(f"  EMA 9/21/50 + RSI14 PARAMETER SWEEP  |  XAUTUSD 5m  |  Nov 17 - Dec 3 2026")
print(f"  {len(DATES)} trading days  |  {CONTRACTS} contracts  |  RR={RR}  |  SWING_BARS={SWING_BARS}")
print(f"{'='*88}")
print(f"  {'RSI B/S':>7}  {'SLmax':>5}  {'Tr':>3}  {'W':>3}  {'L':>3}  "
      f"{'WR%':>5}  {'BE-WR':>6}  {'AvgSL':>6}  {'AvgTP':>6}  {'Net':>9}  {'Note'}")
print(f"  {'-'*78}")

baseline_net = next(r["net"] for r in results if r["rsi_buy"]==55 and r["sl_max"]==50)

for r in results:
    wr_str = f"{r['wr']:.0f}%" if r["trades"] else "  --"
    be_str = f"{r['be_wr']:.0f}%" if r["trades"] else "  --"
    sl_str = f"{r['avg_sl']:.0f}p" if r["trades"] else "  --"
    tp_str = f"{r['avg_tp']:.0f}p" if r["trades"] else "  --"
    net_str = f"${r['net']:+.4f}" if r["trades"] else "   --"
    # Flag if WR is below break-even
    warn = " BELOW-BE" if r["trades"] and r["wr"] < r["be_wr"] else ""
    base = " [BASE]" if r["rsi_buy"]==55 and r["sl_max"]==50 else ""
    print(f"  {r['rsi_buy']:>3}/{r['rsi_sell']:<3}  {r['sl_max']:>5}  {r['trades']:>3}  "
          f"{r['wins']:>3}  {r['losses']:>3}  {wr_str:>5}  {be_str:>6}  "
          f"{sl_str:>6}  {tp_str:>6}  {net_str:>9}{warn}{base}")

print(f"{'='*88}")
print(f"\n  Break-even WR = net_loss / (net_win + net_loss)  per trade")
print(f"  BELOW-BE = win rate below what is needed to be net-positive")
print(f"  SLmax = max allowed SL distance (pips) before signal is skipped")

# Per-day breakdown for the top 3 configs
top3 = [r for r in results if r["trades"] >= 3][:3]
if top3:
    print(f"\n  PER-DAY BREAKDOWN — top {len(top3)} configs by trade count:")
    for r in top3:
        print(f"\n  RSI {r['rsi_buy']}/{r['rsi_sell']}  SLmax={r['sl_max']}  "
              f"-> {r['trades']} trades  {r['wr']:.0f}% WR  ${r['net']:+.4f} net")
        # Re-run to get per-day details
        daily: dict[datetime.date, dict] = {}
        for date in DATES:
            candles = all_candles.get(date, [])
            trades = backtest_day(candles, r["rsi_buy"], r["rsi_sell"], r["sl_max"]) if candles else []
            wins   = sum(1 for t in trades if t["outcome"] == "TP")
            net    = sum(t["net"] for t in trades)
            daily[date] = {"n": len(trades), "w": wins, "net": net}

        cumul = 0.0
        print(f"  {'Date':>10}  {'Tr':>3}  {'W':>3}  {'Net':>8}  {'Cumul':>9}")
        for date in DATES:
            d = daily[date]
            if d["n"] > 0:
                cumul += d["net"]
                print(f"  {str(date):>10}  {d['n']:>3}  {d['w']:>3}  "
                      f"${d['net']:>+.4f}  ${cumul:>+.4f} <")
            else:
                print(f"  {str(date):>10}  {d['n']:>3}    -       --  ${cumul:>+.4f}")

print()
