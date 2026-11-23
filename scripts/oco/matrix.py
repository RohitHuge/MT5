#!/usr/bin/env python3
"""Fast OCO matrix: fetch bars ONCE, simulate every combo in-process.

The per-run HTTP fetch was the bottleneck in the naive version. A 5000-bar
simulation is pure Python arithmetic (~10 ms), so the whole grid is seconds.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from itertools import product

sys.path.insert(0, "/root")
from verify_strategy import Cfg, fetch_bars, simulate, summarise  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ea", default="http://127.0.0.1:8002")
    ap.add_argument("--count", type=int, default=5000)
    ap.add_argument("--days", default="2026-11-16,2026-11-17,2026-11-18,2026-11-19,2026-11-20")
    ap.add_argument("--min-trades", type=int, default=15)
    args = ap.parse_args()

    days = [d.strip() for d in args.days.split(",") if d.strip()]
    bars = fetch_bars(args.ea, args.count)
    if not bars:
        raise SystemExit("no bars")
    print(f"bars {len(bars)}: {bars[0]['time']} .. {bars[-1]['time']}", flush=True)

    # Pre-bucket bars by day so each day simulates only its own session
    by_day: dict[str, list[dict]] = {}
    for d in days:
        key = d.replace("-", ".")
        by_day[d] = [b for b in bars if b["time"].strftime("%Y.%m.%d") == key]
        print(f"  {d}: {len(by_day[d])} bars", flush=True)

    grid = product(
        (10, 15, 20, 25, 30),    # trail_activation_pips
        (5, 10, 15, 20),         # trail_distance_pips
        (20, 30, 40, 50, 60, 80),  # initial_sl_pips
    )

    rows = []
    for act, dist, sl in grid:
        per_day = {}
        valid_pf = []
        for d in days:
            if not by_day[d]:
                continue
            cfg = Cfg(distance_pips=10.0, initial_sl_pips=float(sl),
                      trail_activation_pips=float(act), trail_distance_pips=float(dist),
                      trail_step_pips=5.0, session_filter=1)
            s = summarise(simulate(by_day[d], cfg))
            per_day[d] = s
            if s["trades"] >= args.min_trades and s["profit_factor"]:
                valid_pf.append(s["profit_factor"])

        if not valid_pf:
            continue

        total_net = round(sum(s["net"] for s in per_day.values()), 2)
        total_trades = sum(s["trades"] for s in per_day.values())
        worst = min(valid_pf)
        mean_pf = sum(valid_pf) / len(valid_pf)
        rows.append({
            "act": act, "dist": dist, "sl": sl,
            "mean_pf": round(mean_pf, 3), "min_pf": round(worst, 3),
            "days_pos": sum(1 for s in per_day.values() if s["net"] > 0),
            "days": len(valid_pf), "net": total_net, "trades": total_trades,
            "per_day": per_day,
        })

    rows.sort(key=lambda r: (r["days_pos"], r["mean_pf"]), reverse=True)

    print(f"\n{'act':>4} {'dist':>5} {'sl':>4} {'meanPF':>7} {'minPF':>6} "
          f"{'+days':>6} {'trades':>7} {'net':>9}")
    print("-" * 60)
    for r in rows[:25]:
        print(f"{r['act']:>4} {r['dist']:>5} {r['sl']:>4} {r['mean_pf']:>7.2f} "
              f"{r['min_pf']:>6.2f} {r['days_pos']:>3}/{r['days']:<2} "
              f"{r['trades']:>7} {r['net']:>9.2f}")

    best = rows[0] if rows else None
    if best:
        print(f"\nBest: act={best['act']} dist={best['dist']} sl={best['sl']}")
        for d, s in best["per_day"].items():
            print(f"  {d}: PF={s['profit_factor']:.2f} trades={s['trades']:>3} "
                  f"net={s['net']:>7.2f} win%={s['win_rate']:>5.1f} "
                  f"aw={s['avg_win']:>5.2f} al={s['avg_loss']:>6.2f}")
        json.dump({k: best[k] for k in ("act", "dist", "sl", "mean_pf", "min_pf", "net")},
                  open("/tmp/verify/best.json", "w"), indent=2)


if __name__ == "__main__":
    main()
