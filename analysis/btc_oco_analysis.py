"""
BTCUSD OCO Strategy — Comprehensive Backtest Analysis
======================================================
Tests multiple strategy variants on real Delta prod 5m candles:

Variants:
  1. Baseline (all hours, static cooldown)
  2. Session filters (London / NY / Active hours)
  3. Static cooldown variants (5 / 10 / 15 / 20 / 30 bars)
  4. Dynamic cooldown (win→short, loss→long, streak→pause)
  5. Range filter (only trade when Donchian range is wide = trending)
  6. Best combos

Outputs:
  - Comparison table of all variants
  - Per-day P&L for best variant
  - Hour-of-day win rate heatmap
  - Day-of-week analysis
  - Loss streak analysis
"""
import datetime
import json
import os
import sys
import time

import requests

# ── Instrument ────────────────────────────────────────────────────────────────
SYMBOL   = "BTCUSD"
PIP      = 0.50       # $0.50/pip
BASE_QTY = 0.001      # 0.001 BTC per contract
FEE_RATE = 0.0005     # 0.05% taker per side

BASE_URL  = "https://api.india.delta.exchange"
CACHE_DIR = "analysis/cache"

# OCO core params (from backtest validation)
DONCHIAN        = 20
ENTRY_OFFSET    = 10    # pips
SL_PIP          = 50
TRAIL_ACTIVATE  = 12
TRAIL_DIST      = 8
MIN_RANGE_PIP   = 20    # min Donchian width to arm OCO
ENTRY_SLIP      = 3     # pips
SL_SLIP         = 4     # pips
CONTRACTS       = 1

INR             = 86

# Date range — extend to 60 days for statistical significance
END_DATE   = datetime.date(2026, 12, 7)
START_DATE = END_DATE - datetime.timedelta(days=60)

# ── Fetch ─────────────────────────────────────────────────────────────────────

def fetch(start, end):
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = os.path.join(CACHE_DIR, f"{SYMBOL}_5m_{start}_{end}.json")
    if os.path.exists(cache):
        with open(cache) as f:
            d = json.load(f)
        print(f"  [cache] {len(d)} bars  {start} → {end}")
        return d

    s = int(datetime.datetime(start.year, start.month, start.day,
                              tzinfo=datetime.timezone.utc).timestamp())
    e = int(datetime.datetime(end.year, end.month, end.day, 23, 59, 59,
                              tzinfo=datetime.timezone.utc).timestamp())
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
        print(f"  fetched {len(all_c)} bars...", end="\r")
        time.sleep(0.3)

    seen, unique = set(), []
    for c in sorted(all_c, key=lambda x: x["time"]):
        if c["time"] not in seen:
            seen.add(c["time"])
            unique.append(c)
    filtered = [c for c in unique if s <= c["time"] <= e]
    print(f"\n  {len(filtered)} bars from API")
    if filtered:
        with open(cache, "w") as f:
            json.dump(filtered, f)
    return filtered


def parse_bars(raw):
    bars = []
    for c in raw:
        dt = datetime.datetime.fromtimestamp(c["time"], tz=datetime.timezone.utc)
        bars.append({"ts": c["time"], "dt": dt,
                     "o": float(c["open"]), "h": float(c["high"]),
                     "l": float(c["low"]),  "c": float(c["close"])})
    for i in range(1, len(bars)):
        bars[i]["gap"] = (bars[i]["ts"] - bars[i-1]["ts"]) > 600
    if bars:
        bars[0]["gap"] = False
    return bars


# ── Single trade simulation ───────────────────────────────────────────────────

class Trade:
    __slots__ = ("dir","entry","sl","peak","trail","bar_idx","bar_dt",
                 "exit","exit_dt","exit_reason")
    def __init__(self, d, entry, sl, idx, dt):
        self.dir=d; self.entry=entry; self.sl=sl; self.peak=entry
        self.trail=False; self.bar_idx=idx; self.bar_dt=dt
        self.exit=None; self.exit_dt=None; self.exit_reason=None


def calc_net(t):
    raw = (t.exit - t.entry) * t.dir / PIP
    sl_s = SL_SLIP if t.exit_reason == "sl" else 0
    net_pips = raw - ENTRY_SLIP - sl_s
    gross = net_pips * PIP * BASE_QTY * CONTRACTS
    fee   = t.entry * BASE_QTY * CONTRACTS * FEE_RATE * 2
    return gross - fee, net_pips


# ── Core backtest engine ──────────────────────────────────────────────────────

def run(bars, cooldown_fn=None, session_fn=None, range_min=MIN_RANGE_PIP):
    """
    cooldown_fn(last_net_usd, streak) -> int bars cooldown
    session_fn(dt_utc) -> bool  (True = allowed to trade)
    """
    if cooldown_fn is None:
        cooldown_fn = lambda net, streak: 10
    if session_fn is None:
        session_fn = lambda dt: True

    results = []
    active  = None
    bsc     = 999   # bars since close (start ready)
    streak  = 0     # consecutive losses (negative = win streak)

    for i in range(DONCHIAN, len(bars)):
        b = bars[i]

        if active:
            closed = False; exit_p = 0; reason = ""
            if b.get("gap"):
                exit_p = b["o"]; reason = "gap"; closed = True
            else:
                if active.dir == 1:
                    if b["h"] > active.peak: active.peak = b["h"]
                    if not active.trail and (active.peak - active.entry) >= TRAIL_ACTIVATE * PIP:
                        active.trail = True
                    if active.trail:
                        cand = active.peak - TRAIL_DIST * PIP
                        if cand > active.sl: active.sl = cand
                    if b["l"] <= active.sl: exit_p = active.sl; reason = "sl"; closed = True
                else:
                    if b["l"] < active.peak: active.peak = b["l"]
                    if not active.trail and (active.entry - active.peak) >= TRAIL_ACTIVATE * PIP:
                        active.trail = True
                    if active.trail:
                        cand = active.peak + TRAIL_DIST * PIP
                        if cand < active.sl: active.sl = cand
                    if b["h"] >= active.sl: exit_p = active.sl; reason = "sl"; closed = True

            if closed:
                active.exit = exit_p; active.exit_dt = b["dt"]
                active.exit_reason = reason
                net, _ = calc_net(active)
                if net < 0:
                    streak = max(streak + 1, 1)
                else:
                    streak = min(streak - 1, -1)
                cd = cooldown_fn(net, streak)
                results.append({"t": active, "net": net})
                active = None; bsc = 0
                continue
            continue

        bsc += 1
        cd = cooldown_fn(0, streak)
        if bsc < cd: continue
        if not session_fn(b["dt"]): continue

        wh = max(bars[i-DONCHIAN:i], key=lambda x: x["h"])["h"]
        wl = min(bars[i-DONCHIAN:i], key=lambda x: x["l"])["l"]
        rng = wh - wl
        if rng < range_min * PIP: continue

        mid = (wh + wl) / 2
        bt = mid + ENTRY_OFFSET * PIP
        st = mid - ENTRY_OFFSET * PIP

        if b["h"] >= bt and not b.get("gap"):
            entry = bt + ENTRY_SLIP * PIP
            active = Trade(1, entry, entry - SL_PIP * PIP, i, b["dt"])
            bsc = 0
        elif b["l"] <= st and not b.get("gap"):
            entry = st - ENTRY_SLIP * PIP
            active = Trade(-1, entry, entry + SL_PIP * PIP, i, b["dt"])
            bsc = 0

    if active:
        active.exit = bars[-1]["c"]; active.exit_dt = bars[-1]["dt"]
        active.exit_reason = "eod"
        net, _ = calc_net(active)
        results.append({"t": active, "net": net})

    return results


# ── Stats helper ─────────────────────────────────────────────────────────────

def stats(results, days_total):
    if not results:
        return dict(n=0, wr=0, net=0, net_rs=0, per_day=0, max_dd=0,
                    max_streak=0, days_traded=0)
    wins = [r for r in results if r["net"] > 0]
    losses = [r for r in results if r["net"] <= 0]
    total  = sum(r["net"] for r in results)

    # max drawdown
    eq = 0; peak_eq = 0; max_dd = 0
    cur_streak = 0; max_streak = 0
    for r in results:
        eq += r["net"]
        if eq > peak_eq: peak_eq = eq
        dd = peak_eq - eq
        if dd > max_dd: max_dd = dd
        if r["net"] < 0: cur_streak += 1; max_streak = max(max_streak, cur_streak)
        else: cur_streak = 0

    days_traded = len({r["t"].bar_dt.date() for r in results})
    return dict(
        n=len(results), wr=len(wins)/len(results)*100,
        net=total, net_rs=total*INR,
        per_day=total*INR/max(1, days_total),
        max_dd=max_dd, max_dd_rs=max_dd*INR,
        max_streak=max_streak,
        days_traded=days_traded,
    )


# ── Session helpers ───────────────────────────────────────────────────────────

def sess_all(dt): return True
def sess_london(dt): return 7 <= dt.hour < 16
def sess_ny(dt): return 13 <= dt.hour < 21
def sess_active(dt): return 7 <= dt.hour < 21      # London + NY combined
def sess_asian(dt): return dt.hour < 7 or dt.hour >= 21
def sess_overlap(dt): return 13 <= dt.hour < 16    # London-NY overlap only


# ── Cooldown helpers ─────────────────────────────────────────────────────────

def cd_static(n):
    return lambda net, s: n

def cd_adaptive(win_cd, loss_cd, streak_cd, streak_thresh=3):
    """Short after win, long after loss, very long after streak of losses."""
    def fn(net, streak):
        if streak >= streak_thresh:
            return streak_cd
        elif streak > 0:          # 1-2 losses
            return loss_cd
        else:                     # winning or neutral
            return win_cd
    return fn

def cd_aggressive(win_cd=3, loss_cd=15):
    """Aggressive re-entry after wins, cautious after losses."""
    return lambda net, s: win_cd if s <= 0 else loss_cd


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    print(f"Fetching {SYMBOL} 5m candles  {START_DATE} → {END_DATE} ...")
    raw  = fetch(START_DATE, END_DATE)
    if not raw:
        print("No data"); sys.exit(1)
    bars = parse_bars(raw)
    days_total = (END_DATE - START_DATE).days
    print(f"  {len(bars)} bars,  {days_total} day window\n")

    # ── Define all variants ───────────────────────────────────────────────────
    variants = [
        # name, cooldown_fn, session_fn, range_min
        # --- SESSION FILTERS ---
        ("1. All hours / cd=10",        cd_static(10), sess_all,     MIN_RANGE_PIP),
        ("2. London (07-16 UTC) / cd=10",cd_static(10), sess_london,  MIN_RANGE_PIP),
        ("3. NY (13-21 UTC) / cd=10",   cd_static(10), sess_ny,      MIN_RANGE_PIP),
        ("4. Active (07-21 UTC) / cd=10",cd_static(10), sess_active,  MIN_RANGE_PIP),
        ("5. Asian (21-07 UTC) / cd=10",cd_static(10), sess_asian,   MIN_RANGE_PIP),
        ("6. Overlap (13-16 UTC) / cd=10",cd_static(10),sess_overlap, MIN_RANGE_PIP),

        # --- STATIC COOLDOWN VARIANTS (all hours) ---
        ("7. All hours / cd=5",         cd_static(5),  sess_all,     MIN_RANGE_PIP),
        ("8. All hours / cd=15",        cd_static(15), sess_all,     MIN_RANGE_PIP),
        ("9. All hours / cd=20",        cd_static(20), sess_all,     MIN_RANGE_PIP),
        ("10. All hours / cd=30",       cd_static(30), sess_all,     MIN_RANGE_PIP),

        # --- DYNAMIC COOLDOWN (all hours) ---
        ("11. Adaptive cd (win=5 / loss=15 / streak3=30)",
            cd_adaptive(5, 15, 30, 3), sess_all,  MIN_RANGE_PIP),
        ("12. Adaptive cd (win=3 / loss=20 / streak3=40)",
            cd_adaptive(3, 20, 40, 3), sess_all,  MIN_RANGE_PIP),
        ("13. Aggressive (win=3 / loss=15)",
            cd_aggressive(3, 15),      sess_all,  MIN_RANGE_PIP),

        # --- RANGE FILTER (wider = more trending) ---
        ("14. All / range>30pip / cd=10",  cd_static(10), sess_all,  30),
        ("15. All / range>50pip / cd=10",  cd_static(10), sess_all,  50),
        ("16. All / range>80pip / cd=10",  cd_static(10), sess_all,  80),

        # --- BEST COMBOS ---
        ("17. Active hrs + adaptive cd",
            cd_adaptive(5, 15, 30, 3), sess_active, MIN_RANGE_PIP),
        ("18. Active hrs + range>30 + adaptive cd",
            cd_adaptive(5, 15, 30, 3), sess_active, 30),
        ("19. London + range>30 + adaptive cd",
            cd_adaptive(5, 15, 30, 3), sess_london, 30),
        ("20. Active hrs + cd=10 + range>30",
            cd_static(10),             sess_active, 30),
        ("21. Active hrs + cd=5 + range>50",
            cd_static(5),              sess_active, 50),
        ("22. NY + adaptive cd + range>30",
            cd_adaptive(5, 15, 30, 3), sess_ny,     30),
    ]

    # ── Run all variants ──────────────────────────────────────────────────────
    all_stats = []
    for name, cdfn, sfn, rmin in variants:
        r = run(bars, cdfn, sfn, rmin)
        s = stats(r, days_total)
        all_stats.append((name, s, r))
        print(f"  {name}")
        print(f"    trades={s['n']:4d}  WR={s['wr']:5.1f}%  net=Rs{s['net_rs']:+8.0f}  "
              f"per_day=Rs{s['per_day']:+6.0f}  maxDD=Rs{s['max_dd_rs']:5.0f}  "
              f"streak={s['max_streak']}")

    # ── Comparison table ──────────────────────────────────────────────────────
    print(f"\n{'='*100}")
    print(f"{'VARIANT':<45} {'TRADES':>6} {'WR%':>5} {'NET Rs':>8} {'Rs/DAY':>7} {'MAX_DD_Rs':>9} {'STREAK':>6}")
    print(f"{'='*100}")
    for name, s, _ in all_stats:
        flag = ""
        if s["per_day"] == max(x["per_day"] for _, x, _ in all_stats): flag = " ◄ BEST $/DAY"
        if s["max_dd_rs"] == min(x["max_dd_rs"] for _, x, _ in all_stats if x["n"]>0): flag += " ◄ LOWEST DD"
        print(f"{name:<45} {s['n']:>6} {s['wr']:>5.1f} {s['net_rs']:>8.0f} "
              f"{s['per_day']:>7.0f} {s['max_dd_rs']:>9.0f} {s['max_streak']:>6}{flag}")

    # ── Hour-of-day analysis (baseline, all hours) ────────────────────────────
    baseline_results = all_stats[0][2]
    print(f"\n{'='*70}")
    print("HOUR-OF-DAY ANALYSIS (UTC) — All hours baseline")
    print(f"{'='*70}")
    print(f"{'HOUR':>4} {'TRADES':>6} {'WINS':>5} {'WR%':>5} {'NET_Rs':>8} {'AVG_Rs':>7}")
    hour_data = {}
    for r in baseline_results:
        h = r["t"].bar_dt.hour
        if h not in hour_data: hour_data[h] = []
        hour_data[h].append(r["net"])
    for h in sorted(hour_data):
        nets = hour_data[h]
        wins = sum(1 for n in nets if n > 0)
        total_rs = sum(nets) * INR
        bar = "█" * max(0, int(total_rs/50)) if total_rs > 0 else "▒" * max(0, int(-total_rs/50))
        print(f"  {h:02d}:00  {len(nets):>5}  {wins:>4}  {wins/len(nets)*100:>5.0f}%  "
              f"{total_rs:>8.0f}  {total_rs/len(nets):>7.1f}  {bar[:30]}")

    # ── Day-of-week analysis ──────────────────────────────────────────────────
    print(f"\n{'='*70}")
    print("DAY-OF-WEEK ANALYSIS — All hours baseline")
    print(f"{'='*70}")
    days_names = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]
    dow_data = {}
    for r in baseline_results:
        d = r["t"].bar_dt.weekday()
        if d not in dow_data: dow_data[d] = []
        dow_data[d].append(r["net"])
    for d in sorted(dow_data):
        nets = dow_data[d]
        wins = sum(1 for n in nets if n > 0)
        total_rs = sum(nets) * INR
        print(f"  {days_names[d]}  trades={len(nets):>4}  WR={wins/len(nets)*100:>5.1f}%  "
              f"net=Rs{total_rs:>8.0f}  avg=Rs{total_rs/len(nets):>6.1f}")

    # ── Per-day P&L for the BEST combo ───────────────────────────────────────
    # Find best combo by per_day
    best_idx = max(range(len(all_stats)), key=lambda i: all_stats[i][1]["per_day"])
    best_name, best_s, best_r = all_stats[best_idx]

    print(f"\n{'='*70}")
    print(f"DAILY P&L — Best variant: {best_name}")
    print(f"Trades={best_s['n']}  WR={best_s['wr']:.1f}%  "
          f"Net=Rs{best_s['net_rs']:+.0f}  MaxDD=Rs{best_s['max_dd_rs']:.0f}")
    print(f"{'='*70}")
    day_pnl = {}
    day_trades = {}
    day_wins = {}
    for r in best_r:
        d = r["t"].bar_dt.date()
        day_pnl[d]    = day_pnl.get(d, 0) + r["net"]
        day_trades[d] = day_trades.get(d, 0) + 1
        day_wins[d]   = day_wins.get(d, 0) + (1 if r["net"] > 0 else 0)
    total_days = len(day_pnl)
    win_days   = sum(1 for v in day_pnl.values() if v > 0)
    for d in sorted(day_pnl):
        v = day_pnl[d]; n = day_trades[d]; w = day_wins[d]
        dow = days_names[d.weekday()]
        bar = "█" * max(0, int(v*INR/30)) if v > 0 else "▒" * max(0, int(-v*INR/30))
        flag = " ✓" if v > 0 else " ✗"
        print(f"  {d} {dow}  Rs{v*INR:>+8.1f}  {n:>2}trades {w}/{n}W  {bar[:30]}{flag}")
    print(f"\n  Winning days: {win_days}/{total_days}  ({win_days/total_days*100:.1f}%)")

    # ── Loss streak drill-down ────────────────────────────────────────────────
    print(f"\n{'='*70}")
    print(f"LOSS STREAK ANALYSIS — All hours baseline")
    print(f"{'='*70}")
    streak_hist = {}
    cs = 0
    for r in baseline_results:
        if r["net"] < 0:
            cs += 1
        else:
            if cs > 0:
                streak_hist[cs] = streak_hist.get(cs, 0) + 1
            cs = 0
    if cs > 0:
        streak_hist[cs] = streak_hist.get(cs, 0) + 1
    for k in sorted(streak_hist):
        cost_rs = k * (SL_PIP + ENTRY_SLIP + SL_SLIP) * PIP * BASE_QTY * CONTRACTS * INR
        print(f"  {k}-loss streak: {streak_hist[k]:>3} times  (Rs{cost_rs:.0f} worst case per streak)")

    # ── Summary recommendation ────────────────────────────────────────────────
    # Find best by per_day that also has max_streak <= 5 (reliable)
    reliable = [(n,s,r) for n,s,r in all_stats if s["n"]>0 and s["max_streak"] <= 7]
    if reliable:
        best_reliable = max(reliable, key=lambda x: x[1]["per_day"])
        print(f"\n{'='*70}")
        print(f"RECOMMENDATION (best reliable variant: streak ≤ 7)")
        print(f"{'='*70}")
        n,s,_ = best_reliable
        print(f"  Variant: {n}")
        print(f"  Trades/day: {s['n']/days_total:.1f}")
        print(f"  Win rate  : {s['wr']:.1f}%")
        print(f"  Net 60d   : Rs{s['net_rs']:+.0f}")
        print(f"  Per day   : Rs{s['per_day']:+.0f} (1 contract)")
        print(f"  Max streak: {s['max_streak']}")
        print(f"  Max DD    : Rs{s['max_dd_rs']:.0f}")
        print()
        print(f"  At 3 contracts: Rs{s['per_day']*3:+.0f}/day  |  Max DD: Rs{s['max_dd_rs']*3:.0f}")
        print(f"  At 5 contracts: Rs{s['per_day']*5:+.0f}/day  |  Max DD: Rs{s['max_dd_rs']*5:.0f}")


if __name__ == "__main__":
    main()
