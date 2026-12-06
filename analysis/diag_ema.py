"""Quick diagnostic: why are EMA crosses blocked on large-range days?"""
import datetime, json, os, statistics, requests, time

SYMBOL = "XAUTUSD"; RESOLUTION = "5m"; BASE_URL = "https://api.india.delta.exchange"
CACHE_DIR = "analysis/cache"; CONTRACTS = 50; CONTRACT_OZ = 0.001; PIP = 0.10
FEE_RATE = 0.0001052; SL_BUFFER_PIP = 1.5; SL_MAX_PIPS = 50; SWING_BARS = 4; RR = 1.5
SESSION_START = 7; SESSION_END = 21; EMA_FAST = 9; EMA_MID = 21; EMA_SLOW = 50
RSI_PERIOD = 14; RSI_BUY = 55; RSI_SELL = 45

def fetch_candles(date):
    cache = os.path.join(CACHE_DIR, f"XAUTUSD_5m_{date}.json")
    if os.path.exists(cache):
        with open(cache) as f: return json.load(f)
    start_dt = datetime.datetime(date.year, date.month, date.day, tzinfo=datetime.timezone.utc)
    end_dt = start_dt + datetime.timedelta(days=1)
    s, e = int(start_dt.timestamp()), int(end_dt.timestamp())
    all_c = []; chunk_end = e
    while chunk_end > s:
        chunk_start = max(s, chunk_end - 3600 * 8)
        r = requests.get(f"{BASE_URL}/v2/history/candles",
            params={"symbol": SYMBOL, "resolution": RESOLUTION, "start": chunk_start, "end": chunk_end}, timeout=20)
        r.raise_for_status()
        data = r.json().get("result") or []
        if not data: break
        all_c.extend(data); chunk_end = chunk_start; time.sleep(0.3)
    seen, unique = set(), []
    for c in sorted(all_c, key=lambda x: x["time"]):
        if c["time"] not in seen: seen.add(c["time"]); unique.append(c)
    filtered = [c for c in unique if s <= c["time"] < e]
    if filtered:
        with open(cache, "w") as f: json.dump(filtered, f)
    return filtered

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
    gains = []; losses = []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i-1]; gains.append(max(d, 0)); losses.append(max(-d, 0))
    avg_g = statistics.mean(gains[:period]); avg_l = statistics.mean(losses[:period])
    result[period] = 100 - 100/(1+avg_g/avg_l) if avg_l else 100.0
    for i in range(period+1, len(closes)):
        g, l = gains[i-1], losses[i-1]
        avg_g = (avg_g*(period-1)+g)/period; avg_l = (avg_l*(period-1)+l)/period
        result[i] = 100 - 100/(1+avg_g/avg_l) if avg_l else 100.0
    return result

for date in [datetime.date(2026,11,17), datetime.date(2026,11,18), datetime.date(2026,11,19),
             datetime.date(2026,11,23), datetime.date(2026,11,24)]:
    candles = fetch_candles(date)
    if not candles: print(f"{date}: no data"); continue
    closes = [c["close"] for c in candles]
    highs  = [c["high"]  for c in candles]
    lows   = [c["low"]   for c in candles]
    times  = [datetime.datetime.fromtimestamp(c["time"], tz=datetime.timezone.utc) for c in candles]
    ema9 = calc_ema(closes, EMA_FAST); ema21 = calc_ema(closes, EMA_MID)
    ema50 = calc_ema(closes, EMA_SLOW); rsi = calc_rsi(closes, RSI_PERIOD)
    day_range = (max(c["high"] for c in candles) - min(c["low"] for c in candles)) / PIP
    print(f"\n{date}  range={day_range:.0f}pip  open={candles[0]['open']:.2f}  close={candles[-1]['close']:.2f}")
    n_cross = 0
    for i in range(EMA_SLOW+RSI_PERIOD+SWING_BARS+1, len(candles)-1):
        hour = times[i].hour
        if not (SESSION_START <= hour < SESSION_END): continue
        if any(v is None for v in [ema9[i], ema9[i-1], ema21[i], ema21[i-1], ema50[i], rsi[i]]): continue
        cross_up   = ema9[i-1] <= ema21[i-1] and ema9[i] > ema21[i]
        cross_down = ema9[i-1] >= ema21[i-1] and ema9[i] < ema21[i]
        if not (cross_up or cross_down): continue
        n_cross += 1
        dirn = "BUY" if cross_up else "SEL"
        reasons = []
        if cross_up:
            if closes[i] <= ema50[i]: reasons.append(f"close({closes[i]:.1f})<EMA50({ema50[i]:.1f})")
            if rsi[i] <= RSI_BUY:    reasons.append(f"RSI={rsi[i]:.0f}<={RSI_BUY}")
        else:
            if closes[i] >= ema50[i]: reasons.append(f"close({closes[i]:.1f})>EMA50({ema50[i]:.1f})")
            if rsi[i] >= RSI_SELL:   reasons.append(f"RSI={rsi[i]:.0f}>={RSI_SELL}")
        status = "PASS" if not reasons else f"block: {', '.join(reasons)}"
        if n_cross <= 8:
            print(f"  {times[i].strftime('%H:%M')} {dirn}  {status}")
