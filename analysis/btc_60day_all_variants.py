"""
BTC OCO — 60-Day All-Variants Backtest (Phase 2)
==================================================
Runs every variant we have ever defined — V01-V22, N01-N15 — on the full
60-day dataset (Oct 8 – Dec 7, 2026). This is the definitive ranking.

Purpose:
  • Assign final AGGRESSIVE / MEDIUM / SAFE slot variants
  • Reject anything that looked good on 3 weeks but collapses over 60 days
  • Pick top 6 strategies for the adaptive selector

Safe tier criterion: minimum drawdown, maximum profit-to-drawdown ratio.
  Reject safe candidates with MaxDD > Rs 60 or max streak > 4.

Output:
  1. Full ranked table (all variants)
  2. Tier assignments + top 6 picks
  3. Comparison with V22 60-day baseline from original report
"""
import datetime, json, math, os, sys, requests
from collections import defaultdict

# ── Constants ─────────────────────────────────────────────────────────────────
SYMBOL         = "BTCUSD"
PIP            = 0.50
BASE_QTY       = 0.001
FEE_RATE       = 0.0005
CONTRACTS      = 1
INR            = 86.0

DONCHIAN       = 20
ENTRY_OFFSET   = 10
SL_PIPS        = 20
TRAIL_ACTIVATE = 12
TRAIL_DIST     = 8
TRAIL_STEP     = 4
ENTRY_SLIP     = 2
SL_SLIP        = 3

BASE_URL  = "https://api.india.delta.exchange"
CACHE_DIR = os.path.join(os.path.dirname(__file__), "cache")
CACHE_FILE = os.path.join(CACHE_DIR, "BTCUSD_5m_2026-10-08_2026-12-07.json")
DAYS = 60   # Oct 8 – Dec 7


# ── Data ──────────────────────────────────────────────────────────────────────

def load_bars():
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE) as f:
            raw = json.load(f)
        print(f"[cache] {len(raw)} bars  Oct 8 – Dec 7, 2026")
        return raw
    raise FileNotFoundError(f"Cache not found: {CACHE_FILE}\nRun btc_3week_multivariant.py first to populate it.")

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


# ── Trade ─────────────────────────────────────────────────────────────────────

class Trade:
    __slots__ = ("dir","entry","sl","peak","trail","bar_dt","exit","exit_dt","exit_reason","trail_hit")
    def __init__(self, d, entry, sl, dt):
        self.dir=d; self.entry=entry; self.sl=sl
        self.peak=entry; self.trail=False; self.trail_hit=False
        self.bar_dt=dt; self.exit=None; self.exit_dt=None; self.exit_reason=None

def calc_net(t):
    raw_pips = (t.exit - t.entry) * t.dir / PIP
    sl_s = SL_SLIP if t.exit_reason == "sl" else 0
    gross = (raw_pips - ENTRY_SLIP - sl_s) * PIP * BASE_QTY * CONTRACTS
    fee   = t.entry * BASE_QTY * CONTRACTS * FEE_RATE * 2
    return gross - fee


# ── Engine ────────────────────────────────────────────────────────────────────

def run(bars, cooldown_fn, session_fn, range_min_pip=0,
        entry_filter_fn=None, arm_override_fn=None):
    results = []
    active  = None
    bsc     = 999
    streak  = 0

    for i in range(DONCHIAN, len(bars)):
        b = bars[i]

        if active is not None:
            if b.get("gap"):
                active.exit=b["o"]; active.exit_dt=b["dt"]; active.exit_reason="gap"
                net = calc_net(active)
                streak = (streak+1) if net < 0 else 0
                results.append({"t":active,"net":net,"net_rs":net*INR,"cd":cooldown_fn(net,streak,b["dt"])})
                active=None; bsc=0; continue
            else:
                h,l = b["h"],b["l"]
                closed=False; exit_p=0.0; reason=""
                if active.dir == 1:
                    if h > active.peak: active.peak=h
                    if not active.trail and (active.peak-active.entry) >= TRAIL_ACTIVATE*PIP:
                        active.trail=True
                    if active.trail:
                        cand=round(active.peak-TRAIL_DIST*PIP,2)
                        if cand > active.sl+TRAIL_STEP*PIP: active.sl=cand; active.trail_hit=True
                    if l <= active.sl: exit_p=active.sl; reason="sl"; closed=True
                else:
                    if l < active.peak: active.peak=l
                    if not active.trail and (active.entry-active.peak) >= TRAIL_ACTIVATE*PIP:
                        active.trail=True
                    if active.trail:
                        cand=round(active.peak+TRAIL_DIST*PIP,2)
                        if cand < active.sl-TRAIL_STEP*PIP: active.sl=cand; active.trail_hit=True
                    if h >= active.sl: exit_p=active.sl; reason="sl"; closed=True
                if closed:
                    active.exit=exit_p; active.exit_dt=b["dt"]; active.exit_reason=reason
                    net=calc_net(active)
                    streak=(streak+1) if net<0 else 0
                    results.append({"t":active,"net":net,"net_rs":net*INR,"cd":cooldown_fn(net,streak,b["dt"])})
                    active=None; bsc=0; continue
            continue

        bsc += 1
        boom = arm_override_fn(bars, i) if arm_override_fn else False
        if not boom:
            if bsc < cooldown_fn(0, streak, b["dt"]): continue
        if not session_fn(b["dt"]): continue

        wh = max(bars[i-DONCHIAN:i], key=lambda x: x["h"])["h"]
        wl = min(bars[i-DONCHIAN:i], key=lambda x: x["l"])["l"]
        if (wh-wl)/PIP < range_min_pip: continue

        mid   = (wh+wl)/2
        buy_s = round(mid + ENTRY_OFFSET*PIP, 2)
        sel_s = round(mid - ENTRY_OFFSET*PIP, 2)

        if b.get("gap"): continue
        direction = None
        if   b["h"] >= buy_s: direction=1
        elif b["l"] <= sel_s: direction=-1
        if direction is None: continue
        if entry_filter_fn and not entry_filter_fn(bars, i, direction): continue

        if direction == 1:
            entry = buy_s + ENTRY_SLIP*PIP
            active = Trade(1, entry, entry-SL_PIPS*PIP, b["dt"])
        else:
            entry = sel_s - ENTRY_SLIP*PIP
            active = Trade(-1, entry, entry+SL_PIPS*PIP, b["dt"])
        bsc=0

    if active:
        active.exit=bars[-1]["c"]; active.exit_dt=bars[-1]["dt"]; active.exit_reason="eod"
        results.append({"t":active,"net":calc_net(active),"net_rs":calc_net(active)*INR,"cd":0})
    return results


# ── Sessions ──────────────────────────────────────────────────────────────────

def sess_all(dt):       return True
def sess_london(dt):    return 7 <= dt.hour < 16
def sess_ny(dt):        return 13 <= dt.hour < 21
def sess_active(dt):    return 7 <= dt.hour < 21
def sess_asian(dt):     return dt.hour < 7 or dt.hour >= 21
def sess_overlap(dt):   return 13 <= dt.hour < 16
def sess_golden(dt):    return 14 <= dt.hour < 17
def sess_pre_ny(dt):    return 11 <= dt.hour < 13
def sess_no_dead(dt):   return not (10 <= dt.hour < 13)
def sess_v22(dt):       return (13 <= dt.hour < 21) and dt.weekday() != 5


# ── Cooldowns ─────────────────────────────────────────────────────────────────

def cd_static(n):
    def fn(net, streak, dt=None): return n
    return fn

def cd_v11():
    def fn(net, streak, dt=None):
        return 30 if streak>=3 else (15 if streak>0 else 5)
    return fn

def cd_v12():
    def fn(net, streak, dt=None):
        return 40 if streak>=3 else (20 if streak>0 else 3)
    return fn

def cd_v13():
    def fn(net, streak, dt=None):
        return 15 if streak>0 else 3
    return fn

def cd_aggressive():
    def fn(net, streak, dt=None):
        return 20 if streak>=3 else (10 if streak>0 else 3)
    return fn

def cd_pre_ny():
    def fn(net, streak, dt=None):
        return 10 if streak>0 else 3
    return fn

def cd_time_weighted():
    def fn(net, streak, dt=None):
        if dt and 14 <= dt.hour < 17:
            return 20 if streak>=3 else (8 if streak>0 else 3)
        return 30 if streak>=3 else (15 if streak>0 else 10)
    return fn


# ── Helpers ───────────────────────────────────────────────────────────────────

def boom_detector(bars, i):
    if i < 3: return False
    return abs(bars[i-1]["c"] - bars[i-3]["c"]) > 150*PIP

def trend_confirm(bars, i, direction):
    if i < 3: return False
    c1,c2,c3 = bars[i-1]["c"],bars[i-2]["c"],bars[i-3]["c"]
    return (c1>c2>c3) if direction==1 else (c1<c2<c3)


# ── Stats ─────────────────────────────────────────────────────────────────────

def stats(results):
    if not results:
        return dict(n=0,wins=0,losses=0,wr=0.0,net_rs=0.0,
                    rs_day=0.0,max_dd_rs=0.0,max_streak=0,
                    avg_win_rs=0.0,avg_loss_rs=0.0,
                    risk_score=0.0,sharpe=0.0,win_days_pct=0.0)
    wins   = [r for r in results if r["net"]>0]
    losses = [r for r in results if r["net"]<=0]
    total  = sum(r["net"] for r in results)

    eq=0.0; peak=0.0; max_dd=0.0; cur_s=0; max_s=0
    for r in results:
        eq += r["net"]
        if eq>peak: peak=eq
        dd = peak-eq
        if dd>max_dd: max_dd=dd
        if r["net"]<0: cur_s+=1; max_s=max(max_s,cur_s)
        else: cur_s=0

    daily = defaultdict(float)
    for r in results:
        daily[r["t"].bar_dt.date()] += r["net"]*INR
    dvals = list(daily.values())
    n_act = len(dvals)
    mean_d = sum(dvals)/n_act if n_act else 0
    std_d  = math.sqrt(sum((x-mean_d)**2 for x in dvals)/n_act) if n_act>1 else 1
    win_days = sum(1 for v in dvals if v>0)

    max_dd_rs = max_dd*INR
    rs_day    = total*INR/DAYS
    risk_score = rs_day/max_dd_rs if max_dd_rs>0 else rs_day

    return dict(
        n           = len(results),
        wins        = len(wins),
        losses      = len(losses),
        wr          = len(wins)/len(results)*100,
        net_rs      = total*INR,
        rs_day      = rs_day,
        max_dd_rs   = max_dd_rs,
        max_streak  = max_s,
        avg_win_rs  = sum(r["net"] for r in wins)/len(wins)*INR if wins else 0,
        avg_loss_rs = sum(r["net"] for r in losses)/len(losses)*INR if losses else 0,
        risk_score  = risk_score,
        sharpe      = mean_d/std_d if std_d>0 else 0,
        win_days_pct= win_days/n_act*100 if n_act else 0,
    )


# ── Variant registry ──────────────────────────────────────────────────────────

def build_variants():
    # (label, group, cooldown_fn, session_fn, range_min_pip, entry_filter, arm_override)
    return [
        # ── V01–V22: Original 60-day variants ────────────────────────────────
        ("V01 all/cd10",          "orig", cd_static(10), sess_all,     0,  None,         None),
        ("V02 london/cd10",       "orig", cd_static(10), sess_london,  0,  None,         None),
        ("V03 ny/cd10",           "orig", cd_static(10), sess_ny,      0,  None,         None),
        ("V04 active/cd10",       "orig", cd_static(10), sess_active,  0,  None,         None),
        ("V05 asian/cd10",        "orig", cd_static(10), sess_asian,   0,  None,         None),
        ("V06 overlap/cd10",      "orig", cd_static(10), sess_overlap, 0,  None,         None),
        ("V07 all/cd5",           "orig", cd_static(5),  sess_all,     0,  None,         None),
        ("V08 all/cd15",          "orig", cd_static(15), sess_all,     0,  None,         None),
        ("V09 all/cd20",          "orig", cd_static(20), sess_all,     0,  None,         None),
        ("V10 all/cd30",          "orig", cd_static(30), sess_all,     0,  None,         None),
        ("V11 all/dyn5-15-30",    "orig", cd_v11(),      sess_all,     0,  None,         None),
        ("V12 all/dyn3-20-40",    "orig", cd_v12(),      sess_all,     0,  None,         None),
        ("V13 all/dyn3-15",       "orig", cd_v13(),      sess_all,     0,  None,         None),
        ("V17 active/dyn5-15-30", "orig", cd_v11(),      sess_active,  0,  None,         None),
        ("V19 london/dyn5-15-30", "orig", cd_v11(),      sess_london,  0,  None,         None),
        ("V22 ny/dyn5-15-30",     "orig", cd_v11(),      sess_v22,     0,  None,         None),  # deployed
        # ── New variants (N01–N15) ────────────────────────────────────────────
        ("N01 all/dyn3-10-20",    "new",  cd_aggressive(),sess_all,    0,  None,         None),
        ("N03 all/boom/dyn3",     "new",  cd_aggressive(),sess_all,    0,  None,         boom_detector),
        ("N04 pre-ny/dyn3",       "new",  cd_pre_ny(),   sess_pre_ny,  0,  None,         None),
        ("N06 ny/dyn/r20",        "new",  cd_v11(),      sess_ny,      20, None,         None),
        ("N07 active/dyn5-15-30", "new",  cd_v11(),      sess_active,  0,  None,         None),
        ("N09 ny/time-cd",        "new",  cd_time_weighted(),sess_ny,  0,  None,         None),
        ("N10 no-dead/dyn",       "new",  cd_v11(),      sess_no_dead, 0,  None,         None),
        ("N11 golden/dyn",        "new",  cd_v11(),      sess_golden,  0,  None,         None),
        ("N12 overlap/dyn",       "new",  cd_v11(),      sess_overlap, 0,  None,         None),
        ("N13 ny/trend-confirm",  "new",  cd_v11(),      sess_ny,      0,  trend_confirm,None),
    ]


# ── Tier classification ───────────────────────────────────────────────────────

def classify(s):
    """Assign AGGRESSIVE/MEDIUM/SAFE tier based on trade volume, WR, and drawdown."""
    if s["n"] == 0:
        return "—"
    # SAFE: low drawdown, modest trades, good risk score
    if s["max_dd_rs"] <= 60 and s["max_streak"] <= 4 and s["rs_day"] > 0:
        return "SAFE"
    # AGGRESSIVE: high trade count, high Rs/day
    if s["n"] >= 800 and s["rs_day"] >= 150:
        return "AGGRESSIVE"
    # MEDIUM: everything else that's profitable
    if s["rs_day"] > 0:
        return "MEDIUM"
    return "WEAK"


# ── Printer helpers ───────────────────────────────────────────────────────────

def row(rank, label, s, tier, star=""):
    if s["n"] == 0:
        return f"  {rank:>2}  {label:<26}  {'—':>5}  {'—':>7}  {'—':>6}  {'—':>8}  {'—':>7}  {'—':>7}  {'—':>6}  {'—':>8}  {'—':>8}  {tier:<10}"
    wl = f"{s['wins']}/{s['losses']}"
    return (f"  {rank:>2}  {label:<26}  {s['n']:>5}  {wl:>7}  {s['wr']:>5.1f}%  "
            f"{s['net_rs']:>+8.0f}  {s['rs_day']:>+7.1f}  {s['max_dd_rs']:>7.1f}  "
            f"{s['max_streak']:>6}  {s['risk_score']:>8.2f}  {s['win_days_pct']:>7.1f}%"
            f"  {tier:<10}{star}")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    W = 120
    sep = "=" * W

    print(sep)
    print("  BTC OCO — Phase 2: 60-Day All-Variants Backtest")
    print(f"  Window: Oct 8 – Dec 7, 2026  ({DAYS} calendar days, real Delta prod data)")
    print(f"  Params: SL={SL_PIPS}pip  Trail: activate={TRAIL_ACTIVATE}pip dist={TRAIL_DIST}pip step={TRAIL_STEP}pip")
    print(f"  Slippage: entry={ENTRY_SLIP}pip SL={SL_SLIP}pip  |  1 contract  |  INR={INR}")
    print(sep)

    raw  = load_bars()
    bars = parse_bars(raw)
    print(f"  {len(bars)} bars loaded\n")

    variants = build_variants()

    all_stats = []
    for (label, group, cd, sess, rng, efn, aofn) in variants:
        res = run(bars, cd, sess, rng, efn, aofn)
        s   = stats(res)
        tier = classify(s)
        all_stats.append((label, group, s, res, tier))

    # Sort by risk score
    all_stats.sort(key=lambda x: x[2]["risk_score"], reverse=True)

    # Assign ranks
    for rank, item in enumerate(all_stats, 1):
        item[2]["rank"] = rank

    # ── Full ranked table ─────────────────────────────────────────────────────
    print(sep)
    print("  FULL RANKED TABLE — All Variants (by risk-adjusted score = Rs/day ÷ MaxDD)")
    print(sep)
    hdr = (f"  {'#':>2}  {'Variant':<26}  {'N':>5}  {'W/L':>7}  {'WR%':>6}  "
           f"{'Net Rs':>8}  {'Rs/day':>7}  {'MaxDD':>7}  {'Stk':>6}  {'RiskScr':>8}  {'WinDay%':>8}  Tier")
    print(hdr)
    print("  " + "-"*(W-2))
    for rank, (label, group, s, _, tier) in enumerate(all_stats, 1):
        star = " ◆" if rank <= 6 else ""
        print(row(rank, label, s, tier, star))

    # ── Original V01-V22 reference results (for context) ─────────────────────
    print()
    print(sep)
    print("  ORIGINAL 60-DAY BACKTEST RESULTS — V01–V22 Reference")
    print("  (These match the published catalogue; small diffs from exact engine differences are normal)")
    print(sep)
    orig_ref = {
        "V01 all/cd10":73.2,"V02 london/cd10":72.3,"V03 ny/cd10":76.5,
        "V04 active/cd10":73.1,"V05 asian/cd10":74.5,"V06 overlap/cd10":78.7,
        "V07 all/cd5":73.4,"V08 all/cd15":71.4,"V09 all/cd20":75.4,
        "V10 all/cd30":75.3,"V11 all/dyn5-15-30":78.4,"V12 all/dyn3-20-40":80.4,
        "V13 all/dyn3-15":80.6,"V17 active/dyn5-15-30":76.8,
        "V19 london/dyn5-15-30":75.2,"V22 ny/dyn5-15-30":78.5,
    }
    print(f"  {'Variant':<26}  {'Orig WR%':>8}  {'This WR%':>8}  {'Rs/day':>8}  {'MaxDD':>7}  {'Score':>7}  Tier")
    print("  " + "-"*80)
    orig_items = [(l,g,s,r,t) for (l,g,s,r,t) in all_stats if g=="orig"]
    orig_items.sort(key=lambda x: x[0])
    for (label, _, s, _, tier) in orig_items:
        orig_wr = orig_ref.get(label, "—")
        if s["n"] == 0:
            print(f"  {label:<26}  {str(orig_wr):>8}  {'—':>8}  {'—':>8}  {'—':>7}  {'—':>7}  {tier}")
        else:
            diff = f"({s['wr']-orig_wr:+.1f}%)" if isinstance(orig_wr, float) else ""
            print(f"  {label:<26}  {str(orig_wr):>8}  {s['wr']:>7.1f}%  "
                  f"{s['rs_day']:>+8.1f}  {s['max_dd_rs']:>7.1f}  "
                  f"{s['risk_score']:>7.2f}  {tier}  {diff}")

    # ── Tier deep-dive ────────────────────────────────────────────────────────
    for tier_name, tier_label in [("AGGRESSIVE","HIGH TRADE COUNT — use when trending, daily PnL < Rs 500"),
                                   ("MEDIUM","BALANCED DEFAULT — use in normal conditions"),
                                   ("SAFE","CAPITAL PROTECTION — use in drawdown or above Rs 1000/day")]:
        tier_items = [(l,s,t) for (l,_,s,_,t) in all_stats if t == tier_name]
        print()
        print(sep)
        print(f"  TIER: {tier_name}  —  {tier_label}")
        print(sep)
        if not tier_items:
            print("  (none)")
            continue
        for label, s, _ in tier_items:
            wl = f"{s['wins']}/{s['losses']}"
            print(f"  {label:<26}  N={s['n']:>4}  WR={s['wr']:>5.1f}%  "
                  f"Rs/day={s['rs_day']:>+7.1f}  MaxDD={s['max_dd_rs']:>6.1f}  "
                  f"Streak={s['max_streak']:>2}  Score={s['risk_score']:>6.2f}  "
                  f"WinDays={s['win_days_pct']:>5.1f}%")

    # ── Top 6 picks with tier assignment ─────────────────────────────────────
    print()
    print(sep)
    print("  TOP 6 STRATEGY PICKS — Final Tier Assignment")
    print(sep)

    top6 = all_stats[:6]

    # Assign slots from top 6 by tier preference
    aggr_picks = [(l,s) for l,_,s,_,t in top6 if t=="AGGRESSIVE"]
    med_picks  = [(l,s) for l,_,s,_,t in top6 if t=="MEDIUM"]
    safe_picks = [(l,s) for l,_,s,_,t in top6 if t=="SAFE"]

    # Fallback: if a tier is empty in top 6, pull from ranked list
    if not aggr_picks:
        aggr_picks = [(l,s) for l,_,s,_,t in all_stats if t=="AGGRESSIVE"][:2]
    if not med_picks:
        med_picks  = [(l,s) for l,_,s,_,t in all_stats if t=="MEDIUM"][:2]
    if not safe_picks:
        safe_picks = [(l,s) for l,_,s,_,t in all_stats
                      if s["max_dd_rs"]<=60 and s["max_streak"]<=4 and s["rs_day"]>0][:2]

    def print_pick(label, s, slot_name):
        print(f"\n  ── {slot_name} ──────────────────────────────────")
        print(f"     Strategy : {label}")
        print(f"     Trades   : {s['n']} over 60 days  ({s['n']//60:.1f}/day avg)")
        print(f"     Win Rate : {s['wr']:.1f}%  ({s['wins']}W / {s['losses']}L)")
        print(f"     Rs/day   : {s['rs_day']:+.1f}  (net Rs {s['net_rs']:+.0f} over 60 days)")
        print(f"     Max DD   : Rs {s['max_dd_rs']:.1f}")
        print(f"     MaxStreak: {s['max_streak']} consecutive losses")
        print(f"     Risk Scr : {s['risk_score']:.2f}  (Rs/day ÷ MaxDD)")
        print(f"     Sharpe   : {s['sharpe']:.2f}")
        print(f"     WinDays  : {s['win_days_pct']:.1f}% of active days profitable")

    if aggr_picks:
        print_pick(aggr_picks[0][0], aggr_picks[0][1], "AGGRESSIVE SLOT (1)")
        if len(aggr_picks) > 1:
            print_pick(aggr_picks[1][0], aggr_picks[1][1], "AGGRESSIVE SLOT (2 — fallback)")
    if med_picks:
        print_pick(med_picks[0][0], med_picks[0][1], "MEDIUM SLOT (1)")
        if len(med_picks) > 1:
            print_pick(med_picks[1][0], med_picks[1][1], "MEDIUM SLOT (2 — fallback)")
    if safe_picks:
        print_pick(safe_picks[0][0], safe_picks[0][1], "SAFE SLOT (1 — primary)")
        if len(safe_picks) > 1:
            print_pick(safe_picks[1][0], safe_picks[1][1], "SAFE SLOT (2 — anchor/fallback)")

    # ── Deployment-ready summary ──────────────────────────────────────────────
    print()
    print(sep)
    print("  DEPLOYMENT SUMMARY")
    print(sep)
    print()
    print("  Goal state   Regime       → Strategy to use")
    print("  " + "-"*55)

    ag = aggr_picks[0][0]  if aggr_picks else "V13 all/dyn3-15"
    md = med_picks[0][0]   if med_picks  else "V11 all/dyn5-15-30"
    sf = safe_picks[0][0]  if safe_picks else "V22 ny/dyn5-15-30"
    sf2= safe_picks[1][0]  if len(safe_picks)>1 else sf

    print(f"  LOSS_MODE    any          → {sf2}  (maximum protection)")
    print(f"  CHASE_MODE   TRENDING     → {ag}  (press momentum)")
    print(f"  CHASE_MODE   NORMAL       → {ag}")
    print(f"  CHASE_MODE   CHOPPY       → {sf}")
    print(f"  CRUISE_MODE  TRENDING     → {md}")
    print(f"  CRUISE_MODE  NORMAL       → {md}")
    print(f"  CRUISE_MODE  CHOPPY       → {sf}")
    print(f"  DONE_MODE    any          → {sf2}  (lock gains)")

    # ── V22 baseline comparison ───────────────────────────────────────────────
    print()
    print(sep)
    print("  COMPARISON vs V22 (DEPLOYED BASELINE)")
    print(sep)
    v22_item = next((s for l,_,s,_,t in all_stats if "V22" in l), None)
    if v22_item:
        print(f"  V22 (deployed):  WR={v22_item['wr']:.1f}%  Rs/day={v22_item['rs_day']:+.1f}  "
              f"MaxDD={v22_item['max_dd_rs']:.1f}  Score={v22_item['risk_score']:.2f}  "
              f"Streak={v22_item['max_streak']}")
        print()
        for label, _, s, _, tier in all_stats[:6]:
            uplift = ((s['rs_day']/v22_item['rs_day'])-1)*100 if v22_item['rs_day'] else 0
            print(f"  {label:<26}  Rs/day={s['rs_day']:>+7.1f}  "
                  f"({uplift:>+5.0f}% vs V22)  MaxDD={s['max_dd_rs']:>5.1f}  Tier={tier}")

    print()
    print(sep)
    print("  NEXT STEPS")
    print(sep)
    print("  1. Update VARIANTS_CATALOGUE.md with these 60-day results")
    print("  2. Implement Phase 3 (GoalTracker) + Phase 4 (RegimeDetector)")
    print("  3. Wire top-6 slots into StrategySelector (Phase 5)")
    print("  4. 3-week live paper run with adaptive system (Phase 8)")
    print(sep)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
