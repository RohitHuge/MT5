"""LONDON_ONLY looked best (+$61 vs -$317). Is it stable per day, or luck?"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "analysis" / "vantage2" / "oco_trades_v3.csv"


def load() -> pd.DataFrame:
    d = pd.read_csv(CSV).drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["broker_hour"] = d.opened_at.dt.hour
    d["utc_hour"] = (d.broker_hour - 2) % 24
    d["date"] = d.opened_at.dt.date
    d["mfe"] = (d.peak - d.entry).abs() / 0.10
    return d[d.date.astype(str) != "2026-12-04"]


def stats(s: pd.DataFrame) -> tuple[int, float, float, float]:
    if not len(s):
        return 0, 0.0, 0.0, 0.0
    w, l = s[s.profit > 0], s[s.profit <= 0]
    pf = w.profit.sum() / max(1e-9, abs(l.profit.sum()))
    return len(s), s.profit.sum(), 100 * len(w) / len(s), pf


def main() -> None:
    d = load()
    days = sorted(d.date.unique())

    modes = {
        "ALL (now)":        lambda h: True,
        "LONDON_ONLY":      lambda h: 7 <= h < 16,
        "NY_ONLY":          lambda h: 12 <= h < 21,
        "LONDON_NY":        lambda h: (7 <= h < 16) or (12 <= h < 21),
        "drop 07-09":       None,   # handled separately (broker hour)
        "drop 07-09+18-21": None,
    }

    print("=" * 96)
    print("PER-DAY STABILITY OF EACH OPTION")
    print("=" * 96)
    for name, fn in modes.items():
        print(f"\n  {name}")
        if fn is not None:
            for day in days:
                g = d[(d.date == day) & (d.utc_hour.apply(fn))]
                n, net, win, pf = stats(g)
                print(f"    {day}  n={n:>5}  net={net:>+9.2f}  win={win:>5.1f}%  PF={pf:>5.2f}")
            n, net, win, pf = stats(d[d.utc_hour.apply(fn)])
            print(f"    TOTAL    n={n:>5}  net={net:>+9.2f}  win={win:>5.1f}%  PF={pf:>5.2f}")
        else:
            hrs = [7, 8, 9] if name == "drop 07-09" else [7, 8, 9, 18, 19, 20, 21]
            for day in days:
                g = d[(d.date == day) & (~d.broker_hour.isin(hrs))]
                n, net, win, pf = stats(g)
                print(f"    {day}  n={n:>5}  net={net:>+9.2f}  win={win:>5.1f}%  PF={pf:>5.2f}")
            n, net, win, pf = stats(d[~d.broker_hour.isin(hrs)])
            print(f"    TOTAL    n={n:>5}  net={net:>+9.2f}  win={win:>5.1f}%  PF={pf:>5.2f}")

    print()
    print("=" * 96)
    print("COMBINED: LONDON_ONLY + BREAKEVEN LOCK (the lock only helps engaged losers)")
    print("=" * 96)
    for name, sel in (("ALL", d), ("LONDON_ONLY", d[d.utc_hour.apply(lambda h: 7 <= h < 16)])):
        base = sel.profit.sum()
        losers = sel[sel.profit < 0]
        redeemable = losers[losers.mfe >= 2.0]
        fixed = base - redeemable.profit.sum()
        print(f"  {name:<14} n={len(sel):>5}  now={base:>+9.2f}  "
              f"with lock={fixed:>+9.2f}  (recovers {-redeemable.profit.sum():.2f} "
              f"from {len(redeemable)} trades)")

    print()
    print("=" * 96)
    print("HOW MUCH OF THE DAY IS LONDON_ONLY LOSING?")
    print("=" * 96)
    for day in days:
        g = d[d.date == day]
        lo = g[g.utc_hour.apply(lambda h: 7 <= h < 16)]
        print(f"  {day}: all {len(g):>5} trades {g.profit.sum():>+9.2f}   "
              f"LONDON {len(lo):>5} trades {lo.profit.sum():>+9.2f}   "
              f"dropped {len(g)-len(lo):>4} trades costing "
              f"{g.profit.sum()-lo.profit.sum():>+9.2f}")


if __name__ == "__main__":
    main()
