"""Before acting on the hour filter, test it per day.

A block that is negative on every day is a filter. One that is negative on
one day is noise. This is the check that stops us chasing randomness.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "analysis" / "vantage2" / "oco_trades_v3.csv"


def load() -> pd.DataFrame:
    d = pd.read_csv(CSV).drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["hour"] = d.opened_at.dt.hour
    d["date"] = d.opened_at.dt.date
    d = d[d.date.astype(str) != "2026-12-04"]
    return d


def main() -> None:
    d = load()
    days = sorted(d.date.unique())
    print("=" * 96)
    print(f"PER-HOUR NET BY DAY  ({len(d)} trades, {len(days)} days)")
    print("=" * 96)
    print(f"{'hour':<7}" + "".join(f"{str(x)[5:]:>12}" for x in days) + f"{'total':>11}  verdict")
    piv = d.pivot_table(index="hour", columns="date", values="profit",
                        aggfunc="sum").reindex(columns=days).fillna(0)
    cut, keep = [], []
    for hr, row in piv.iterrows():
        vals = [row[c] for c in days]
        # only count a day where the hour actually traded
        active = [v for v, c in zip(vals, days)
                  if len(d[(d.hour == hr) & (d.date == c)]) >= 10]
        if len(active) >= 2 and all(v < 0 for v in active):
            tag = "CUT"
            cut.append(hr)
        elif len(active) >= 2 and all(v > 0 for v in active):
            tag = "KEEP"
            keep.append(hr)
        else:
            tag = "mixed"
        print(f"{hr:02d}:00 " + "".join(f"{v:>12.2f}" for v in vals)
              + f"{sum(vals):>11.2f}  {tag}")

    print()
    print("=" * 96)
    print("ACTIONABLE FILTERS — only blocks that are negative on EVERY active day")
    print("=" * 96)
    total = d.profit.sum()
    print(f"  baseline                       n={len(d):>5}  net={total:>+9.2f}")

    blocks = {"07-09": [7, 8, 9], "18-21": [18, 19, 20, 21],
              "02-05": [2, 3, 4, 5], "07-09 + 18-21": [7, 8, 9, 18, 19, 20, 21]}
    for name, hrs in blocks.items():
        sub = d[d.hour.isin(hrs)]
        # stability: negative on each active day?
        per_day = []
        for day in days:
            g = sub[sub.date == day]
            if len(g) >= 10:
                per_day.append((str(day), g.profit.sum()))
        stable = all(v < 0 for _, v in per_day)
        print(f"  drop {name:<16} n={len(sub):>5}  net={sub.profit.sum():>+9.2f}"
              f"  -> kept {total - sub.profit.sum():>+9.2f}"
              f"   per-day {[(a, round(b,1)) for a,b in per_day]}"
              f"  {'STABLE' if stable else 'NOT stable'}")

    print()
    print("=" * 96)
    print("WHAT 'DROPPING' COSTS — how many good trades are thrown away")
    print("=" * 96)
    for name, hrs in (("07-09", [7, 8, 9]), ("18-21", [18, 19, 20, 21]),
                      ("07-09 + 18-21", [7, 8, 9, 18, 19, 20, 21])):
        sub = d[d.hour.isin(hrs)]
        w = sub[sub.profit > 0]
        print(f"  {name:<16} removed trades {len(sub):>5}  "
              f"of which profitable {len(w):>4}  "
              f"good money thrown away {w.profit.sum():>+8.2f}  "
              f"bad money avoided {abs(sub[sub.profit<=0].profit.sum()):>8.2f}")

    print()
    print("=" * 96)
    print("SAMPLE SIZE WARNING")
    print("=" * 96)
    for day in days:
        g = d[d.date == day]
        print(f"  {day}: {len(g):>5} trades   "
              f"hours covered {g.hour.nunique():>2}")
    print()
    print("  With 3 days, 'negative on every day' rests on 3 observations.")
    print("  Treat these as hypotheses to forward-test, not proven edges.")

    print()
    print("=" * 96)
    print("BREAKEVEN MATH UNDER EACH FILTER")
    print("=" * 96)
    print(f"{'filter':<24}{'n':>7}{'win%':>7}{'need%':>7}{'gap':>7}{'PF':>7}{'net $':>10}")
    for name, hrs in (("none", []), ("drop 07-09", [7, 8, 9]),
                      ("drop 18-21", [18, 19, 20, 21]),
                      ("drop 07-09 + 18-21", [7, 8, 9, 18, 19, 20, 21])):
        s = d[~d.hour.isin(hrs)] if hrs else d
        w, l = s[s.profit > 0], s[s.profit <= 0]
        pay = w.profit.mean() / abs(l.profit.mean())
        need = 100 / (1 + pay)
        pf = w.profit.sum() / max(1e-9, abs(l.profit.sum()))
        print(f"{name:<24}{len(s):>7}{100*len(w)/len(s):>7.1f}{need:>7.1f}"
              f"{100*len(w)/len(s)-need:>+7.1f}{pf:>7.2f}{s.profit.sum():>10.2f}")


if __name__ == "__main__":
    main()
