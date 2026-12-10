"""
BTC OCO Backtest — Dec 9-10, 2026
===================================
Exact live strategy params (matching deployed engine):
  SL=20 pips, trail_activate=12, trail_dist=8, entry_offset=10
  Donchian=20 bars, bar_resolution=5m

Variants tested:
  Session: all / NY (13-21 UTC) / golden (14-17 UTC) / target (14-18:30 UTC)
  Cooldown: static-10 / dynamic(5/15/30) / dynamic(3/20/40)
  Range filter: none / >20pip / >30pip

Dec 9 (Wednesday) = full trading day
Dec 10 (Thursday, until 06:00 UTC) = overnight / Asian session
"""
import datetime
import json
import os
import sys
import requests

# ── Live strategy constants (must match trader/config.py) ─────────────────────
SYMBOL          = "BTCUSD"
PIP             = 0.50
BASE_QTY        = 0.001
FEE_RATE        = 0.0005
CONTRACTS       = 1
INR             = 86.0

DONCHIAN        = 20       # bars
ENTRY_OFFSET    = 10       # pips above/below midpoint
SL_PIPS         = 20       # initial SL (matches initial_sl_pips=20)
TRAIL_ACTIVATE  = 12       # pips profit before trail starts
TRAIL_DIST      = 8        # pips trail distance
TRAIL_STEP      = 4        # pips minimum ratchet step
ENTRY_SLIP      = 2        # pips slippage on entry (realistic for BTC)
SL_SLIP         = 3        # pips slippage on SL hit

BASE_URL   = "https://api.india.delta.exchange"
CACHE_DIR  = "analysis/cache"

START = datetime.date(2026, 12, 9)
END   = datetime.date(2026, 12, 10)


# ── Data fetch ────────────────────────────────────────────────────────────────

def fetch(start, end):
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = os.path.join(CACHE_DIR, f"{SYMBOL}_5m_{start}_{end}.json")
    if os.path.exists(cache):
        with open(cache) as f:
            d = json.load(f)
        print(f"[cache] {len(d)} bars  {start} -> {end}")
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

    seen, unique = set(), []
    for c in sorted(all_c, key=lambda x: x["time"]):
        if c["time"] not in seen:
            seen.add(c["time"])
            unique.append(c)
    filtered = [c for c in unique if s <= c["time"] <= e]
    print(f"[api] {len(filtered)} bars fetched")
    if filtered:
        with open(cache, "w") as f:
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
    __slots__ = ("dir","entry","sl","peak","trail","bar_idx","bar_dt",
                 "exit","exit_dt","exit_reason","trail_hit")
    def __init__(self, d, entry, sl, idx, dt):
        self.dir = d; self.entry = entry; self.sl = sl
        self.peak = entry; self.trail = False; self.trail_hit = False
        self.bar_idx = idx; self.bar_dt = dt
        self.exit = None; self.exit_dt = None; self.exit_reason = None


def calc_net(t):
    raw_pips = (t.exit - t.entry) * t.dir / PIP
    sl_s = SL_SLIP if t.exit_reason == "sl" else 0
    net_pips = raw_pips - ENTRY_SLIP - sl_s
    gross = net_pips * PIP * BASE_QTY * CONTRACTS
    fee   = t.entry * BASE_QTY * CONTRACTS * FEE_RATE * 2
    return gross - fee, net_pips


# ── Backtest engine (candle-close SL — matches Phase 4B) ─────────────────────

def run(bars, cooldown_fn, session_fn, range_min_pip=0):
    """
    Candle-close SL/trail — SL and trail checked at bar close (H/L of completed bar).
    This matches the backtest methodology and Phase 4B live implementation.
    """
    results = []
    active  = None
    bsc     = 999    # bars since close
    streak  = 0      # consecutive losses (>0 = losing, 0 = neutral/winning)

    for i in range(DONCHIAN, len(bars)):
        b = bars[i]

        # ── Manage open trade (candle-close SL/trail) ─────────────────────
        if active is not None:
            closed = False; exit_p = 0; reason = ""

            if b.get("gap"):
                exit_p = b["o"]; reason = "gap"; closed = True
            else:
                bar_h = b["h"]; bar_l = b["l"]

                if active.dir == 1:   # LONG
                    # Update peak from bar high
                    if bar_h > active.peak:
                        active.peak = bar_h
                    # Activate trail
                    if not active.trail and (active.peak - active.entry) >= TRAIL_ACTIVATE * PIP:
                        active.trail = True
                    # Ratchet trail SL (candle-close)
                    if active.trail:
                        cand = round(active.peak - TRAIL_DIST * PIP, 2)
                        if cand > active.sl + TRAIL_STEP * PIP:
                            active.sl = cand
                            active.trail_hit = True
                    # SL check vs bar low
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
                cd = cooldown_fn(net, streak)
                results.append({
                    "t": active, "net": net, "net_pips": net_pips,
                    "net_rs": net * INR, "cd": cd,
                })
                active = None; bsc = 0
                continue
            continue

        # ── Cooldown + session gate ───────────────────────────────────────
        bsc += 1
        cd = cooldown_fn(0, streak)
        if bsc < cd:
            continue
        if not session_fn(b["dt"]):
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

        # ── Entry check vs current bar ────────────────────────────────────
        if b.get("gap"):
            continue
        if b["h"] >= buy_s:
            entry = buy_s + ENTRY_SLIP * PIP
            active = Trade(1, entry, entry - SL_PIPS * PIP, i, b["dt"])
            bsc = 0
        elif b["l"] <= sel_s:
            entry = sel_s - ENTRY_SLIP * PIP
            active = Trade(-1, entry, entry + SL_PIPS * PIP, i, b["dt"])
            bsc = 0

    # Close any open trade at end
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

def sess_all(dt):   return True
def sess_ny(dt):    return 13 <= dt.hour < 21                               # 6:30 PM – 2:30 AM IST
def sess_golden(dt): return 14 <= dt.hour < 17                              # 7:30 PM – 10:30 PM IST (best 3h)
def sess_target(dt): return 14 <= dt.hour or (dt.hour == 18 and dt.minute < 30)  # 7:30 PM – midnight IST (14:00-18:30 UTC)
def sess_target_exact(dt):                                                   # 14:00–18:30 UTC exactly
    return (14 <= dt.hour < 18) or (dt.hour == 18 and dt.minute < 30)
def sess_asian(dt): return dt.hour < 7 or dt.hour >= 21                     # midnight – 12:30 PM IST
def sess_dec9(dt):  return dt.date() == datetime.date(2026, 12, 9)
def sess_dec9_ny(dt): return dt.date() == datetime.date(2026, 12, 9) and 13 <= dt.hour < 21


# ── Cooldowns ─────────────────────────────────────────────────────────────────

def cd_static(n):
    return lambda net, s: n

def cd_dynamic_balanced():      # Variant 11 — deployed config
    def fn(net, streak):
        if streak >= 3: return 30
        elif streak > 0: return 15
        else: return 5
    return fn

def cd_dynamic_conservative():  # Variant 12 — lowest drawdown
    def fn(net, streak):
        if streak >= 3: return 40
        elif streak > 0: return 20
        else: return 3
    return fn


# ── Stats ─────────────────────────────────────────────────────────────────────

def stats(results):
    if not results:
        return dict(n=0, wr=0.0, net_usd=0.0, net_rs=0.0, max_dd_rs=0.0,
                    max_streak=0, wins=0, losses=0, avg_win_rs=0.0, avg_loss_rs=0.0)
    wins   = [r for r in results if r["net"] > 0]
    losses = [r for r in results if r["net"] <= 0]
    total  = sum(r["net"] for r in results)

    eq = 0; peak_eq = 0; max_dd = 0
    cur_s = 0; max_s = 0
    for r in results:
        eq += r["net"]
        if eq > peak_eq: peak_eq = eq
        dd = peak_eq - eq
        if dd > max_dd: max_dd = dd
        if r["net"] < 0: cur_s += 1; max_s = max(max_s, cur_s)
        else: cur_s = 0

    return dict(
        n          = len(results),
        wins       = len(wins),
        losses     = len(losses),
        wr         = len(wins) / len(results) * 100,
        net_usd    = total,
        net_rs     = total * INR,
        max_dd_rs  = max_dd * INR,
        max_streak = max_s,
        avg_win_rs = (sum(r["net"] for r in wins)   / len(wins)   * INR) if wins   else 0,
        avg_loss_rs= (sum(r["net"] for r in losses) / len(losses) * INR) if losses else 0,
    )


def fmt(s):
    if s["n"] == 0:
        return "  No trades"
    return (
        f"  Trades: {s['n']:3d}  W/L: {s['wins']}/{s['losses']}  "
        f"WR: {s['wr']:5.1f}%  "
        f"Net: Rs {s['net_rs']:+7.2f}  "
        f"MaxDD: Rs {s['max_dd_rs']:5.2f}  "
        f"Streak: {s['max_streak']}  "
        f"AvgW: Rs {s['avg_win_rs']:+6.2f}  AvgL: Rs {s['avg_loss_rs']:+6.2f}"
    )


# ── Trade detail printer ──────────────────────────────────────────────────────

def print_trades(results, label):
    print(f"\n  {'#':>3}  {'Time (UTC)':>19}  {'Dir':>4}  {'Entry':>9}  {'Exit':>9}  "
          f"{'SL':>9}  {'Reason':>5}  {'Net Rs':>8}  {'Trail'}")
    print("  " + "-"*95)
    for i, r in enumerate(results, 1):
        t = r["t"]
        ist_open  = t.bar_dt + datetime.timedelta(hours=5, minutes=30)
        ist_close = t.exit_dt + datetime.timedelta(hours=5, minutes=30) if t.exit_dt else None
        trail_str = "TRAIL" if t.trail_hit else ""
        reason    = "trail-SL" if (t.exit_reason == "sl" and t.trail_hit) else t.exit_reason
        sign      = "BUY " if t.dir == 1 else "SELL"
        pnl_str   = f"{r['net_rs']:+7.2f}"
        print(f"  {i:>3}  {str(ist_open)[:-9]:>19} IST  {sign}  "
              f"{t.entry:>9.2f}  {t.exit:>9.2f}  {t.sl:>9.2f}  "
              f"{reason:>8}  {pnl_str:>8}  {trail_str}")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    print("=" * 90)
    print("  BTC OCO Backtest — Dec 9-10 2026 (exact live strategy params)")
    print(f"  SL={SL_PIPS}pip  Trail: activate={TRAIL_ACTIVATE}pip dist={TRAIL_DIST}pip step={TRAIL_STEP}pip")
    print(f"  Entry offset={ENTRY_OFFSET}pip  Donchian={DONCHIAN}bars  Slippage: entry={ENTRY_SLIP}pip SL={SL_SLIP}pip")
    print("=" * 90)

    # Fetch 2 days + 2 days prior context (need 20 Donchian bars = 100 min = warm-up)
    # Fetch Dec 7-10 to have warm-up bars
    raw = fetch(datetime.date(2026, 12, 7), END)
    all_bars = parse_bars(raw)
    print(f"  Total bars loaded: {len(all_bars)} (Dec 7-10)")

    # Filter to Dec 9-10 for display (keep full set for Donchian warm-up)
    dec9_start = datetime.datetime(2026, 12, 9, 0, 0, tzinfo=datetime.timezone.utc)
    dec10_end  = datetime.datetime(2026, 12, 10, 23, 59, tzinfo=datetime.timezone.utc)
    dec9_bars  = [b for b in all_bars if b["dt"] >= dec9_start]
    print(f"  Dec 9-10 bars: {len(dec9_bars)}")
    if dec9_bars:
        print(f"  Price range: {min(b['l'] for b in dec9_bars):.2f} – {max(b['h'] for b in dec9_bars):.2f}")
    print()

    days = 2  # Dec 9 + Dec 10

    variants = [
        # label, cooldown_fn, session_fn, range_min_pip
        ("1. All hours / static-10",          cd_static(10),           sess_all,          0),
        ("2. All hours / dynamic(5/15/30)",    cd_dynamic_balanced(),   sess_all,          0),
        ("3. NY session / static-10",          cd_static(10),           sess_ny,           0),
        ("4. NY session / dynamic(5/15/30)",   cd_dynamic_balanced(),   sess_ny,           0),
        ("5. Golden 14-17 UTC / static-10",    cd_static(10),           sess_golden,       0),
        ("6. Golden 14-17 UTC / dynamic",      cd_dynamic_balanced(),   sess_golden,       0),
        ("7. Target 7:30PM-midnight / static", cd_static(10),           sess_target_exact, 0),
        ("8. Target 7:30PM-midnight / dynamic",cd_dynamic_balanced(),   sess_target_exact, 0),
        ("9. Dec 9 only / all hours",          cd_static(10),           sess_dec9,         0),
        ("10. Dec 9 / NY session",             cd_static(10),           sess_dec9_ny,      0),
        ("11. All / dynamic / range>20pip",    cd_dynamic_balanced(),   sess_all,          20),
        ("12. NY / dynamic / range>20pip",     cd_dynamic_balanced(),   sess_ny,           20),
        ("13. Target / dynamic / range>20pip", cd_dynamic_balanced(),   sess_target_exact, 20),
        ("14. Conservative(3/20/40) / NY",     cd_dynamic_conservative(),sess_ny,          0),
        ("15. Asian (21-07 UTC) / static-10",  cd_static(10),           sess_asian,        0),
    ]

    print(f"  {'Variant':<43}  {'N':>3}  {'W/L':>7}  {'WR%':>6}  {'Net Rs':>9}  "
          f"{'MaxDD Rs':>9}  {'Streak':>6}  {'AvgW Rs':>8}  {'AvgL Rs':>8}")
    print("  " + "-"*120)

    best_variant = None
    best_net = -999999
    all_results = {}

    for label, cd, sess, rng in variants:
        res = run(all_bars, cd, sess, rng)
        # Filter to Dec 9-10 results only
        res_dec9 = [r for r in res if r["t"].bar_dt >= dec9_start]
        s = stats(res_dec9)
        all_results[label] = res_dec9

        wl_str = f"{s['wins']}/{s['losses']}"
        print(f"  {label:<43}  {s['n']:>3}  {wl_str:>7}  {s['wr']:>5.1f}%  "
              f"{s['net_rs']:>+9.2f}  {s['max_dd_rs']:>9.2f}  {s['max_streak']:>6}  "
              f"{s['avg_win_rs']:>+8.2f}  {s['avg_loss_rs']:>+8.2f}")

        if s["net_rs"] > best_net and s["n"] > 0:
            best_net = s["net_rs"]
            best_variant = (label, res_dec9)

    # ── Dec 9 hour-of-day breakdown ───────────────────────────────────────────
    print()
    print("=" * 90)
    print("  HOUR-OF-DAY BREAKDOWN (Dec 9) — All Hours / Static-10 (Variant 1)")
    print("  All times shown in IST (UTC+5:30)")
    print("=" * 90)

    baseline_res = all_results["1. All hours / static-10"]
    hourly = {}
    for r in baseline_res:
        ist = r["t"].bar_dt + datetime.timedelta(hours=5, minutes=30)
        h = ist.hour
        if h not in hourly:
            hourly[h] = []
        hourly[h].append(r)

    print(f"  {'IST Hour':>12}  {'UTC Hour':>9}  {'Trades':>7}  {'W/L':>7}  {'WR%':>6}  {'Net Rs':>9}  {'AvgW':>8}  {'AvgL':>8}")
    print("  " + "-"*80)
    target_hours_ist = list(range(19, 24)) + [0]  # 7:30 PM – midnight IST = 19:00-23:59 IST
    for h in sorted(hourly.keys()):
        rs = hourly[h]
        wins   = [r for r in rs if r["net"] > 0]
        losses = [r for r in rs if r["net"] <= 0]
        wr     = len(wins) / len(rs) * 100 if rs else 0
        net_rs = sum(r["net_rs"] for r in rs)
        avg_w  = sum(r["net_rs"] for r in wins)   / len(wins)   if wins   else 0
        avg_l  = sum(r["net_rs"] for r in losses) / len(losses) if losses else 0
        utc_h  = (h - 5) % 24  # approximate UTC
        marker = " <<< TARGET" if h in target_hours_ist else ""
        print(f"  {h:>5}:00 IST  {utc_h:>5}:00 UTC  {len(rs):>7}  {len(wins)}/{len(losses):>5}  "
              f"{wr:>5.1f}%  {net_rs:>+9.2f}  {avg_w:>+8.2f}  {avg_l:>+8.2f}{marker}")

    # ── Detailed trade log for best variant ───────────────────────────────────
    print()
    print("=" * 90)
    if best_variant:
        label, res = best_variant
        s = stats(res)
        print(f"  BEST VARIANT: {label}")
        print(f"  {fmt(s)}")
        print_trades(res, label)
    else:
        print("  No trades in any variant for Dec 9-10.")

    # ── Target session deep-dive ───────────────────────────────────────────────
    print()
    print("=" * 90)
    print("  TARGET SESSION DEEP-DIVE: 7:30 PM – midnight IST (14:00–18:30 UTC)")
    print("=" * 90)
    target_res = all_results["8. Target 7:30PM-midnight / dynamic"]
    s = stats(target_res)
    print(f"  {fmt(s)}")
    if target_res:
        print_trades(target_res, "Target/dynamic")

    # ── Dec 9 vs Dec 10 split ─────────────────────────────────────────────────
    print()
    print("=" * 90)
    print("  DAY SPLIT (Variant 4: NY/dynamic)")
    print("=" * 90)
    ny_dyn = all_results["4. NY session / dynamic(5/15/30)"]
    dec9_only  = [r for r in ny_dyn if r["t"].bar_dt.date() == datetime.date(2026, 12, 9)]
    dec10_only = [r for r in ny_dyn if r["t"].bar_dt.date() == datetime.date(2026, 12, 10)]

    for day, res in [("Dec  9 (Wednesday)", dec9_only), ("Dec 10 (Thursday)", dec10_only)]:
        s = stats(res)
        print(f"  {day}: {fmt(s)}")
        if res:
            print_trades(res, day)
        print()

    print("=" * 90)
    print("  STRATEGY CONFIRMATION vs 60-day backtest")
    print("=" * 90)
    ny_all = all_results["4. NY session / dynamic(5/15/30)"]
    s_ny   = stats(ny_all)
    print(f"  60-day baseline WR (NY+dynamic): ~78.4%")
    print(f"  Dec 9-10 WR (NY+dynamic):        {s_ny['wr']:.1f}%  ({s_ny['n']} trades)")
    print(f"  Dec 9-10 net:                    Rs {s_ny['net_rs']:+.2f}")
    print()
    print("  Note: 2-day sample is too small for statistical conclusions.")
    print("  Use as spot-check only. Trust the 60-day WR for strategy validity.")
    print("=" * 90)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
