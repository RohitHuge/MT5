"""
BTC OCO — 3-Week Multi-Variant Backtest
========================================
Tests all proposed N01–N15 variants plus anchor variants (V07/V11/V13/V22)
against 3 weeks of real BTCUSD 5m data: Nov 17 – Dec 7, 2026.

Purpose: rank variants by risk-adjusted return before wiring up the adaptive
strategy selector. Top 10 from here → 60-day deep backtest → slot assignment.

Data: loads existing analysis/cache/BTCUSD_5m_2026-10-08_2026-12-07.json.
Full 60-day data is used for Donchian warm-up; only Nov 17+ trades are counted.

Variants tested:
  Anchors:  V07, V11, V13, V22
  New:      N01, N02, N03, N04, N06, N07, N08, N09, N10, N11, N12, N13, N15
  Skipped:  N05 (multi-entry — engine not yet multi-position), N14 (too stateful)

Output: ranked table by risk-adjusted score (net Rs/day ÷ maxDD Rs).
"""
import datetime
import json
import os
import sys
import math
import requests
from collections import defaultdict

# ── Constants (must match trader/config.py) ───────────────────────────────────
SYMBOL         = "BTCUSD"
PIP            = 0.50
BASE_QTY       = 0.001
FEE_RATE       = 0.0005
CONTRACTS      = 1
INR            = 86.0

DONCHIAN       = 20
ENTRY_OFFSET   = 10       # pips
SL_PIPS        = 20       # default initial SL
TRAIL_ACTIVATE = 12       # pips profit before trail starts
TRAIL_DIST     = 8        # pips trail distance
TRAIL_STEP     = 4        # pips minimum ratchet step
ENTRY_SLIP     = 2        # entry slippage
SL_SLIP        = 3        # SL slippage

BASE_URL  = "https://api.india.delta.exchange"
CACHE_DIR = os.path.join(os.path.dirname(__file__), "cache")

# 3-week analysis window
ANALYSIS_START = datetime.datetime(2026, 11, 17, 0, 0, tzinfo=datetime.timezone.utc)
ANALYSIS_END   = datetime.datetime(2026, 12,  7, 23, 59, tzinfo=datetime.timezone.utc)

# Full cache range (for warm-up)
CACHE_START = datetime.date(2026, 10, 8)
CACHE_END   = datetime.date(2026, 12, 7)


# ── Data loading ──────────────────────────────────────────────────────────────

def load_cache():
    """Load 60-day cache. Fetches from API if not found."""
    cache_path = os.path.join(CACHE_DIR, f"{SYMBOL}_5m_{CACHE_START}_{CACHE_END}.json")
    if os.path.exists(cache_path):
        with open(cache_path) as f:
            d = json.load(f)
        print(f"[cache] {len(d)} bars loaded  ({CACHE_START} -> {CACHE_END})")
        return d

    print("[cache] not found — fetching from API...")
    os.makedirs(CACHE_DIR, exist_ok=True)
    s = int(datetime.datetime(CACHE_START.year, CACHE_START.month, CACHE_START.day,
                              tzinfo=datetime.timezone.utc).timestamp())
    e = int(datetime.datetime(CACHE_END.year, CACHE_END.month, CACHE_END.day,
                              23, 59, 59, tzinfo=datetime.timezone.utc).timestamp())
    all_c = []
    chunk_end = e
    while chunk_end > s:
        chunk_start = max(s, chunk_end - 3600 * 48)
        r = requests.get(f"{BASE_URL}/v2/history/candles",
                         params={"symbol": SYMBOL, "resolution": "5m",
                                 "start": chunk_start, "end": chunk_end}, timeout=20)
        r.raise_for_status()
        data = r.json().get("result") or []
        if not data:
            break
        all_c.extend(data)
        chunk_end = chunk_start

    seen, unique = set(), []
    for c in sorted(all_c, key=lambda x: x["time"]):
        if c["time"] not in seen:
            seen.add(c["time"])
            unique.append(c)
    filtered = [c for c in unique if s <= c["time"] <= e]
    print(f"[api] {len(filtered)} bars fetched")
    if filtered:
        with open(cache_path, "w") as f:
            json.dump(filtered, f)
    return filtered


def parse_bars(raw):
    bars = []
    for c in raw:
        dt = datetime.datetime.fromtimestamp(c["time"], tz=datetime.timezone.utc)
        bars.append({"ts": c["time"], "dt": dt,
                     "o": float(c["open"]),  "h": float(c["high"]),
                     "l": float(c["low"]),   "c": float(c["close"])})
    for i in range(1, len(bars)):
        bars[i]["gap"] = (bars[i]["ts"] - bars[i-1]["ts"]) > 600
    if bars:
        bars[0]["gap"] = False
    return bars


# ── Trade object ──────────────────────────────────────────────────────────────

class Trade:
    __slots__ = ("dir", "entry", "sl", "initial_sl", "peak", "trail",
                 "bar_idx", "bar_dt", "exit", "exit_dt", "exit_reason", "trail_hit")
    def __init__(self, d, entry, sl, idx, dt):
        self.dir = d; self.entry = entry
        self.sl = sl; self.initial_sl = sl
        self.peak = entry; self.trail = False; self.trail_hit = False
        self.bar_idx = idx; self.bar_dt = dt
        self.exit = None; self.exit_dt = None; self.exit_reason = None


def calc_net(t, sl_slip=SL_SLIP):
    raw_pips = (t.exit - t.entry) * t.dir / PIP
    sl_s = sl_slip if t.exit_reason == "sl" else 0
    net_pips = raw_pips - ENTRY_SLIP - sl_s
    gross = net_pips * PIP * BASE_QTY * CONTRACTS
    fee   = t.entry * BASE_QTY * CONTRACTS * FEE_RATE * 2
    return gross - fee, net_pips


# ── Core backtest engine ──────────────────────────────────────────────────────

def run(
    bars,
    cooldown_fn,            # fn(net, streak, dt) -> int bars
    session_fn,             # fn(dt) -> bool
    range_min_pip=0,        # Donchian range filter
    sl_pips_fn=None,        # fn(bars, i) -> float pips  (None = use SL_PIPS default)
    entry_filter_fn=None,   # fn(bars, i, direction) -> bool  (None = no filter)
    arm_override_fn=None,   # fn(bars, i) -> bool  (True = bypass cooldown, arm now)
):
    """
    Candle-close SL/trail engine — matches Phase 4B live implementation.
    SL and trailing are only checked at bar close using bar H/L.
    """
    results = []
    active  = None
    bsc     = 999    # bars since close
    streak  = 0      # consecutive losses

    for i in range(DONCHIAN, len(bars)):
        b = bars[i]

        # ── Manage open trade (candle-close SL + trail) ───────────────────
        if active is not None:
            closed = False; exit_p = 0.0; reason = ""

            if b.get("gap"):
                exit_p = b["o"]; reason = "gap"; closed = True
            else:
                bar_h = b["h"]; bar_l = b["l"]

                if active.dir == 1:   # LONG
                    if bar_h > active.peak:
                        active.peak = bar_h
                    if not active.trail and (active.peak - active.entry) >= TRAIL_ACTIVATE * PIP:
                        active.trail = True
                    if active.trail:
                        cand = round(active.peak - TRAIL_DIST * PIP, 2)
                        if cand > active.sl + TRAIL_STEP * PIP:
                            active.sl = cand
                            active.trail_hit = True
                    if bar_l <= active.sl:
                        exit_p = active.sl; reason = "sl"; closed = True

                else:                 # SHORT
                    if bar_l < active.peak:
                        active.peak = bar_l
                    if not active.trail and (active.entry - active.peak) >= TRAIL_ACTIVATE * PIP:
                        active.trail = True
                    if active.trail:
                        cand = round(active.peak + TRAIL_DIST * PIP, 2)
                        if cand < active.sl - TRAIL_STEP * PIP:
                            active.sl = cand
                            active.trail_hit = True
                    if bar_h >= active.sl:
                        exit_p = active.sl; reason = "sl"; closed = True

            if closed:
                active.exit = exit_p; active.exit_dt = b["dt"]
                active.exit_reason = reason
                net, net_pips = calc_net(active)
                streak = (streak + 1) if net < 0 else 0
                cd = cooldown_fn(net, streak, b["dt"])
                results.append({
                    "t": active, "net": net, "net_pips": net_pips,
                    "net_rs": net * INR, "cd": cd,
                })
                active = None; bsc = 0
                continue
            continue

        # ── Cooldown gate ─────────────────────────────────────────────────
        bsc += 1
        # Boom override: bypass cooldown if arm_override_fn says so
        boom = arm_override_fn(bars, i) if arm_override_fn else False
        if not boom:
            cd = cooldown_fn(0, streak, b["dt"])
            if bsc < cd:
                continue

        # ── Session gate ──────────────────────────────────────────────────
        if not session_fn(b["dt"]):
            continue

        # ── Analysis window gate ──────────────────────────────────────────
        if b["dt"] < ANALYSIS_START:
            continue

        # ── Donchian channel ──────────────────────────────────────────────
        wh = max(bars[i-DONCHIAN:i], key=lambda x: x["h"])["h"]
        wl = min(bars[i-DONCHIAN:i], key=lambda x: x["l"])["l"]
        rng_pip = (wh - wl) / PIP
        if rng_pip < range_min_pip:
            continue

        mid   = (wh + wl) / 2
        buy_s = round(mid + ENTRY_OFFSET * PIP, 2)
        sel_s = round(mid - ENTRY_OFFSET * PIP, 2)

        # ── Entry check ───────────────────────────────────────────────────
        if b.get("gap"):
            continue

        sl_p = sl_pips_fn(bars, i) if sl_pips_fn else SL_PIPS
        direction = None
        if b["h"] >= buy_s:
            direction = 1
        elif b["l"] <= sel_s:
            direction = -1

        if direction is None:
            continue

        # Optional entry filter (e.g. trend confirmation)
        if entry_filter_fn and not entry_filter_fn(bars, i, direction):
            continue

        if direction == 1:
            entry = buy_s + ENTRY_SLIP * PIP
            active = Trade(1, entry, entry - sl_p * PIP, i, b["dt"])
        else:
            entry = sel_s - ENTRY_SLIP * PIP
            active = Trade(-1, entry, entry + sl_p * PIP, i, b["dt"])
        bsc = 0

    # Close any open trade at end of data
    if active:
        active.exit = bars[-1]["c"]; active.exit_dt = bars[-1]["dt"]
        active.exit_reason = "eod"
        net, net_pips = calc_net(active)
        results.append({
            "t": active, "net": net, "net_pips": net_pips,
            "net_rs": net * INR, "cd": 0,
        })

    return results


# ── Sessions ──────────────────────────────────────────────────────────────────

def sess_all(dt):       return True
def sess_ny(dt):        return 13 <= dt.hour < 21
def sess_active(dt):    return 7 <= dt.hour < 21
def sess_overlap(dt):   return 13 <= dt.hour < 16
def sess_golden(dt):    return 14 <= dt.hour < 17
def sess_pre_ny(dt):    return 11 <= dt.hour < 13
def sess_asian(dt):     return dt.hour < 7 or dt.hour >= 21
def sess_asian_ny(dt):  return dt.hour < 10 or 13 <= dt.hour < 21 or dt.hour >= 21
def sess_no_dead(dt):   return not (10 <= dt.hour < 13)   # skip European dead zone

# V22 session: NY + no Saturday
def sess_v22(dt):
    return (13 <= dt.hour < 21) and (dt.weekday() != 5)


# ── Cooldown factories ────────────────────────────────────────────────────────

def cd_static(n):
    """Static cooldown — always n bars."""
    def fn(net, streak, dt=None): return n
    return fn

def cd_v11():
    """V11/V22: win=5 / loss=15 / streak3=30"""
    def fn(net, streak, dt=None):
        if streak >= 3: return 30
        if streak > 0:  return 15
        return 5
    return fn

def cd_aggressive():
    """N01/N02: win=3 / loss=10 / streak3=20"""
    def fn(net, streak, dt=None):
        if streak >= 3: return 20
        if streak > 0:  return 10
        return 3
    return fn

def cd_v13():
    """V13: win=3 / loss=15 / no streak cap"""
    def fn(net, streak, dt=None):
        return 15 if streak > 0 else 3
    return fn

def cd_pre_ny():
    """N04 pre-NY: win=3 / loss=10 (compact — session is only 2h)"""
    def fn(net, streak, dt=None):
        return 10 if streak > 0 else 3
    return fn

def cd_time_weighted():
    """N09: cd=3 during golden hrs (14-17 UTC), cd=10 otherwise"""
    def fn(net, streak, dt=None):
        if dt is not None and 14 <= dt.hour < 17:
            if streak >= 3: return 20
            if streak > 0:  return 8
            return 3
        else:
            if streak >= 3: return 30
            if streak > 0:  return 15
            return 10
    return fn


# ── Special entry / arm helpers ───────────────────────────────────────────────

def boom_detector(bars, i):
    """N03: returns True if last 3 completed bars' net move > 150pip (momentum burst)."""
    if i < 3:
        return False
    net = abs(bars[i-1]["c"] - bars[i-3]["c"])
    return net > 150 * PIP

def trend_confirm(bars, i, direction):
    """N13: BUY only if last 3 closes ascending, SELL only if descending."""
    if i < 3:
        return False
    c1, c2, c3 = bars[i-1]["c"], bars[i-2]["c"], bars[i-3]["c"]
    if direction == 1:   # BUY
        return c1 > c2 > c3
    else:                # SELL
        return c1 < c2 < c3

def atr_sl(bars, i, atr_bars=10):
    """N08: SL pips = 1× ATR of last 10 bars. Minimum 10pip, max 40pip."""
    if i < atr_bars:
        return SL_PIPS
    atr = sum(bars[j]["h"] - bars[j]["l"] for j in range(i-atr_bars, i)) / atr_bars
    pips = atr / PIP
    return max(10.0, min(40.0, pips))


# ── Stats ─────────────────────────────────────────────────────────────────────

def stats(results, days=20):
    if not results:
        return dict(n=0, wins=0, losses=0, wr=0.0, net_rs=0.0, net_rs_day=0.0,
                    max_dd_rs=0.0, max_streak=0, avg_win_rs=0.0, avg_loss_rs=0.0,
                    risk_score=0.0, sharpe=0.0)

    wins   = [r for r in results if r["net"] > 0]
    losses = [r for r in results if r["net"] <= 0]
    total  = sum(r["net"] for r in results)

    # Drawdown
    eq = 0.0; peak_eq = 0.0; max_dd = 0.0
    cur_s = 0; max_s = 0
    for r in results:
        eq += r["net"]
        if eq > peak_eq: peak_eq = eq
        dd = peak_eq - eq
        if dd > max_dd: max_dd = dd
        if r["net"] < 0: cur_s += 1; max_s = max(max_s, cur_s)
        else: cur_s = 0

    # Per-day P&L for Sharpe-equivalent
    daily = defaultdict(float)
    for r in results:
        d = r["t"].bar_dt.date()
        daily[d] += r["net"] * INR
    daily_vals = list(daily.values())
    n_days_active = len(daily_vals)
    mean_daily = sum(daily_vals) / n_days_active if n_days_active else 0
    std_daily  = math.sqrt(sum((x - mean_daily)**2 for x in daily_vals) / n_days_active) if n_days_active > 1 else 1
    sharpe = mean_daily / std_daily if std_daily > 0 else 0

    net_rs_day = (total * INR) / days
    max_dd_rs  = max_dd * INR
    risk_score = net_rs_day / max_dd_rs if max_dd_rs > 0 else net_rs_day  # higher = better

    return dict(
        n           = len(results),
        wins        = len(wins),
        losses      = len(losses),
        wr          = len(wins) / len(results) * 100,
        net_rs      = total * INR,
        net_rs_day  = net_rs_day,
        max_dd_rs   = max_dd_rs,
        max_streak  = max_s,
        avg_win_rs  = (sum(r["net"] for r in wins)   / len(wins)   * INR) if wins   else 0,
        avg_loss_rs = (sum(r["net"] for r in losses) / len(losses) * INR) if losses else 0,
        risk_score  = risk_score,
        sharpe      = sharpe,
    )


# ── Variant registry ──────────────────────────────────────────────────────────

def build_variants():
    return [
        # label            cooldown        session       range  sl_fn         entry_filter  arm_override
        # ── Anchors ──────────────────────────────────────────────────────────────────────
        ("V07 all/cd5",    cd_static(5),   sess_all,     0,     None,         None,         None),
        ("V11 all/dyn",    cd_v11(),       sess_all,     0,     None,         None,         None),
        ("V13 all/aggr",   cd_v13(),       sess_all,     0,     None,         None,         None),
        ("V22 ny/dyn/r30", cd_v11(),       sess_v22,     30,    None,         None,         None),
        # ── New: Aggressive tier ─────────────────────────────────────────────────────────
        ("N01 all/dyn3",   cd_aggressive(),sess_all,     0,     None,         None,         None),
        ("N02 all/dyn3/r20",cd_aggressive(),sess_all,    20,    None,         None,         None),
        ("N03 boom/dyn3",  cd_aggressive(),sess_all,     0,     None,         None,         boom_detector),
        ("N04 pre-ny",     cd_pre_ny(),    sess_pre_ny,  0,     None,         None,         None),
        # ── New: Medium tier ─────────────────────────────────────────────────────────────
        ("N06 ny/dyn/r20", cd_v11(),       sess_ny,      20,    None,         None,         None),
        ("N07 active/dyn", cd_v11(),       sess_active,  0,     None,         None,         None),
        ("N08 ny/atr-sl",  cd_v11(),       sess_ny,      0,     atr_sl,       None,         None),
        ("N09 ny/time-cd", cd_time_weighted(),sess_ny,   0,     None,         None,         None),
        ("N10 no-dead/dyn",cd_v11(),       sess_no_dead, 0,     None,         None,         None),
        # ── New: Safe tier ───────────────────────────────────────────────────────────────
        ("N11 golden/dyn", cd_v11(),       sess_golden,  0,     None,         None,         None),
        ("N12 overlap/dyn",cd_v11(),       sess_overlap, 0,     None,         None,         None),
        ("N13 ny/trend",   cd_v11(),       sess_ny,      0,     None,         trend_confirm,None),
        ("N15 ny/r50/dyn", cd_v11(),       sess_ny,      50,    None,         None,         None),
    ]


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    print("=" * 110)
    print("  BTC OCO — 3-Week Multi-Variant Backtest")
    print(f"  Window: {ANALYSIS_START.date()} → {ANALYSIS_END.date()}  (20 calendar days)")
    print(f"  Params: SL={SL_PIPS}pip  Trail: activate={TRAIL_ACTIVATE}pip dist={TRAIL_DIST}pip step={TRAIL_STEP}pip")
    print(f"  Entry offset={ENTRY_OFFSET}pip  Donchian={DONCHIAN}bars  Slippage: entry={ENTRY_SLIP}pip SL={SL_SLIP}pip")
    print("=" * 110)

    raw  = load_cache()
    bars = parse_bars(raw)
    total_bars = len(bars)
    analysis_bars = sum(1 for b in bars if b["dt"] >= ANALYSIS_START)
    print(f"  Total bars in cache: {total_bars}  |  Analysis window bars: {analysis_bars}")
    print()

    days = 20  # Nov 17 – Dec 7 = 20 calendar days

    variants = build_variants()

    # Run all variants
    all_stats = []
    for (label, cd, sess, rng, sl_fn, efn, aofn) in variants:
        sl_fn_wrapped = (lambda b, i, fn=sl_fn: fn(b, i)) if sl_fn else None
        res = run(bars, cd, sess, rng, sl_fn_wrapped, efn, aofn)
        s   = stats(res, days)
        all_stats.append((label, s, res))

    # Sort by risk score descending
    all_stats.sort(key=lambda x: x[1]["risk_score"], reverse=True)

    # ── Summary table ─────────────────────────────────────────────────────────
    print(f"  {'#':>2}  {'Variant':<20}  {'N':>4}  {'W/L':>7}  {'WR%':>6}  "
          f"{'Net Rs':>9}  {'Rs/day':>7}  {'MaxDD':>7}  {'Streak':>6}  "
          f"{'RiskScr':>8}  {'Sharpe':>7}  {'AvgW':>7}  {'AvgL':>7}")
    print("  " + "-" * 108)

    for rank, (label, s, _) in enumerate(all_stats, 1):
        if s["n"] == 0:
            print(f"  {rank:>2}  {label:<20}  {'—':>4}  {'—':>7}  {'—':>6}  "
                  f"{'—':>9}  {'—':>7}  {'—':>7}  {'—':>6}  {'—':>8}  {'—':>7}  {'—':>7}  {'—':>7}")
            continue
        wl  = f"{s['wins']}/{s['losses']}"
        top = " ★" if rank <= 5 else ("  " if rank <= 10 else "  ")
        print(f"  {rank:>2}  {label:<20}  {s['n']:>4}  {wl:>7}  {s['wr']:>5.1f}%  "
              f"{s['net_rs']:>+9.0f}  {s['net_rs_day']:>+7.0f}  {s['max_dd_rs']:>7.0f}  "
              f"{s['max_streak']:>6}  {s['risk_score']:>8.2f}  {s['sharpe']:>7.2f}  "
              f"{s['avg_win_rs']:>+7.1f}  {s['avg_loss_rs']:>+7.1f}{top}")

    # ── Top 5 candidates ──────────────────────────────────────────────────────
    print()
    print("=" * 110)
    print("  TOP 5 CANDIDATES (by risk-adjusted score = Rs/day ÷ MaxDD)")
    print("=" * 110)
    for rank, (label, s, _) in enumerate(all_stats[:5], 1):
        if s["n"] == 0:
            continue
        print(f"  {rank}. {label:<22}  WR={s['wr']:.1f}%  Rs/day={s['net_rs_day']:+.0f}  "
              f"MaxDD={s['max_dd_rs']:.0f}  Score={s['risk_score']:.2f}  Sharpe={s['sharpe']:.2f}")

    # ── Bottom 5 (weakest) ────────────────────────────────────────────────────
    print()
    print("  BOTTOM 5 (weakest risk-adjusted score):")
    for rank, (label, s, _) in enumerate(all_stats[-5:], len(all_stats)-4):
        if s["n"] == 0:
            print(f"  {rank}. {label:<22}  No trades")
            continue
        print(f"  {rank}. {label:<22}  WR={s['wr']:.1f}%  Rs/day={s['net_rs_day']:+.0f}  "
              f"MaxDD={s['max_dd_rs']:.0f}  Score={s['risk_score']:.2f}")

    # ── Anchor comparison ─────────────────────────────────────────────────────
    print()
    print("=" * 110)
    print("  ANCHOR COMPARISON (deployed V22 baseline)")
    print("=" * 110)
    anchors = ["V07 all/cd5", "V11 all/dyn", "V13 all/aggr", "V22 ny/dyn/r30"]
    for label, s, _ in all_stats:
        if label in anchors:
            if s["n"] == 0:
                print(f"  {label:<22}  No trades")
                continue
            print(f"  {label:<22}  WR={s['wr']:.1f}%  Rs/day={s['net_rs_day']:+.0f}  "
                  f"MaxDD={s['max_dd_rs']:.0f}  Score={s['risk_score']:.2f}  "
                  f"Streak={s['max_streak']}")

    # ── Per-day P&L for top 3 ─────────────────────────────────────────────────
    print()
    print("=" * 110)
    print("  PER-DAY P&L — Top 3 variants (Rs, IST date)")
    print("=" * 110)
    for rank, (label, s, res) in enumerate(all_stats[:3], 1):
        if not res:
            continue
        daily = defaultdict(float)
        for r in res:
            d = r["t"].bar_dt.date()
            daily[d] += r["net"] * INR
        print(f"  #{rank} {label}:")
        total_days_traded = 0
        total_days_loss   = 0
        for d in sorted(daily):
            ist_d = datetime.datetime.combine(d, datetime.time(), tzinfo=datetime.timezone.utc) + datetime.timedelta(hours=5, minutes=30)
            sign  = "+" if daily[d] >= 0 else ""
            flag  = " ✗" if daily[d] < 0 else ""
            print(f"    {str(ist_d.date()):>12}  Rs {sign}{daily[d]:6.0f}{flag}")
            total_days_traded += 1
            if daily[d] < 0: total_days_loss += 1
        print(f"    Active days: {total_days_traded}  |  Loss days: {total_days_loss}  "
              f"|  WinDay%: {(total_days_traded-total_days_loss)/total_days_traded*100:.0f}%")
        print()

    # ── Slot assignment recommendation ───────────────────────────────────────
    print("=" * 110)
    print("  SLOT ASSIGNMENT RECOMMENDATION (based on this 3-week run)")
    print("  NOTE: Confirm on 60-day data before wiring into adaptive selector.")
    print("=" * 110)

    aggr_cands = [(l, s) for l, s, _ in all_stats if s["n"] > 0 and s["wr"] >= 70 and s["net_rs_day"] > 0]
    safe_cands = [(l, s) for l, s, _ in all_stats if s["n"] > 0 and s["max_streak"] <= 4 and s["max_dd_rs"] < 100]

    aggr_top = sorted(aggr_cands, key=lambda x: x[1]["net_rs_day"], reverse=True)
    safe_top = sorted(safe_cands, key=lambda x: x[1]["risk_score"], reverse=True)
    medium_top = [(l, s) for l, s, _ in all_stats if s["n"] > 0][:3]

    if aggr_top:
        l, s = aggr_top[0]
        print(f"  AGGRESSIVE slot → {l:<22}  WR={s['wr']:.1f}%  Rs/day={s['net_rs_day']:+.0f}")
    if medium_top:
        l, s = medium_top[0]
        print(f"  MEDIUM slot     → {l:<22}  WR={s['wr']:.1f}%  Rs/day={s['net_rs_day']:+.0f}")
    if safe_top:
        l, s = safe_top[0]
        print(f"  SAFE slot       → {l:<22}  WR={s['wr']:.1f}%  MaxDD={s['max_dd_rs']:.0f}")
    print()
    print("  Run btc_60day_top10.py next with these + top 10 from ranked table.")
    print("=" * 110)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
