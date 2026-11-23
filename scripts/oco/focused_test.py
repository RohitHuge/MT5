#!/usr/bin/env python3
"""Focused test: correct the inverted risk geometry.

The previous sweeps had trail_distance (5-20) far TIGHTER than initial_sl
(80), which caps every winner at ~$1 while losses run to -$8. Break-even
needed an 89% win rate; the strategy delivers 84%.

Here the trail is WIDER than the stop, so one winner can pay for several
losers. M1 candles only, multi-day validation.
"""
from __future__ import annotations

import argparse
import json
import sys

sys.path.insert(0, "/root")
from verify_strategy import Cfg, fetch_bars, simulate, summarise  # noqa: E402

# 10 hand-picked combos spanning "trail wider than stop" and two reference
# points from the old (broken) geometry for comparison.
COMBOS = [
    # label,                sl,  act, dist, tp
    ("A  sl20 trail40",     20,  20,  40,   0),
    ("B  sl20 trail60",     20,  20,  60,   0),
    ("C  sl30 trail60",     30,  25,  60,   0),
    ("D  sl30 trail80",     30,  25,  80,   0),
    ("E  sl20 trail40 tp80", 20, 20,  40,  80),
    ("F  sl30 trail60 tp120", 30, 25,  60, 120),
    ("G  sl25 trail50",     25,  20,  50,   0),
    ("H  sl20 trail100",    20,  20, 100,   0),
    # controls: the old inverted geometry
    ("X1 sl80 trail5 (old)", 80, 10,   5,   0),
    ("X2 sl80 trail20 (old)", 80, 30, 20,   0),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ea", default="http://127.0.0.1:8002")
    ap.add_argument("--count", type=int, default=5000)
    ap.add_argument("--distance", type=float, default=10.0)
    ap.add_argument("--days", default="2026-11-17,2026-11-18,2026-11-19,2026-11-20")
    ap.add_argument("--min-trades", type=int, default=10)
    args = ap.parse_args()

    days = [d.strip() for d in args.days.split(",") if d.strip()]
    bars = fetch_bars(args.ea, args.count)
    print(f"M1 bars: {len(bars)}  {bars[0]['time']} .. {bars[-1]['time']}", flush=True)

    by_day = {}
    for d in days:
        key = d.replace("-", ".")
        by_day[d] = [b for b in bars if b["time"].strftime("%Y.%m.%d") == key]
        if not by_day[d]:
            print(f"  WARNING: no bars for {d}")
    print("bars/day: " + "  ".join(f"{d}={len(v)}" for d, v in by_day.items()), flush=True)

    print(f"\n{'label':<22} {'days+':>5} {'meanPF':>7} {'minPF':>6} "
          f"{'trades':>7} {'net':>9} {'win%':>6} {'aw':>6} {'al':>7} {'need%':>6}")
    print("-" * 92)

    results = []
    for label, sl, act, dist, tp in COMBOS:
        pfs, nets, trades, wins = [], [], 0, 0
        aw_sum = al_sum = 0.0
        n_days = 0
        for d in days:
            if not by_day[d]:
                continue
            cfg = Cfg(distance_pips=args.distance, initial_sl_pips=float(sl),
                      trail_activation_pips=float(act), trail_distance_pips=float(dist),
                      trail_step_pips=5.0, session_filter=1,
                      hard_tp_pips=float(tp))
            s = summarise(simulate(by_day[d], cfg))
            if s["trades"] < args.min_trades:
                continue
            n_days += 1
            trades += s["trades"]
            wins += s["wins"]
            nets.append(s["net"])
            aw_sum += s["avg_win"]
            al_sum += s["avg_loss"]
            if s["profit_factor"]:
                pfs.append(s["profit_factor"])

        if not pfs:
            continue
        aw = aw_sum / n_days
        al = al_sum / n_days
        need = 100.0 * abs(al) / (abs(aw) + abs(al)) if (aw or al) else 100.0
        results.append({
            "label": label, "sl": sl, "act": act, "dist": dist, "tp": tp,
            "mean_pf": sum(pfs) / len(pfs), "min_pf": min(pfs),
            "days_pos": sum(1 for n in nets if n > 0), "days": n_days,
            "trades": trades, "net": sum(nets),
            "win_rate": 100.0 * wins / trades if trades else 0,
            "aw": aw, "al": al, "need": need,
        })

    for r in sorted(results, key=lambda x: (x["days_pos"], x["mean_pf"]), reverse=True):
        print(f"{r['label']:<22} {r['days_pos']:>2}/{r['days']:<2} "
              f"{r['mean_pf']:>7.2f} {r['min_pf']:>6.2f} {r['trades']:>7} "
              f"{r['net']:>9.2f} {r['win_rate']:>6.1f} {r['aw']:>6.2f} "
              f"{r['al']:>7.2f} {r['need']:>6.1f}")

    best = max(results, key=lambda x: (x["days_pos"], x["mean_pf"]))
    print(f"\nBest: {best['label']}  sl={best['sl']} act={best['act']} "
          f"dist={best['dist']} tp={best['tp']}")
    print(f"  avg_win={best['aw']:.2f} avg_loss={best['al']:.2f} "
          f"-> needs {best['need']:.1f}% win rate, achieved {best['win_rate']:.1f}%")

    json.dump({k: best[k] for k in ("label", "sl", "act", "dist", "tp",
                                    "mean_pf", "min_pf", "net", "win_rate")},
              open("/tmp/verify/focused_best.json", "w"), indent=2)


if __name__ == "__main__":
    main()
