"""Is the hourly pattern stable across days, or an artefact of one session?

The whole +$394.90 comes from 2026-12-03 (+$842.75). If a "bad hour" is bad
on every day it is a real edge; if it is bad on one day only it is noise.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "analysis" / "vantage" / "oco_trades.csv"


def load() -> pd.DataFrame:
    d = pd.read_csv(CSV).drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["hour"] = d.opened_at.dt.hour
    d["date"] = d.opened_at.dt.date
    return d


def main() -> None:
    d = load()
    # 2026-11-19 has 38 trades and 2026-11-30 has 22 - drop them, too thin
    d = d[d.date.astype(str).isin(["2026-12-01", "2026-12-02", "2026-12-03"])]
    days = sorted(d.date.unique())

    print("=" * 96)
    print("NET PER HOUR PER DAY  (is the pattern stable?)")
    print("=" * 96)
    print(f"{'hour':<6}" + "".join(f"{str(x)[5:]:>12}" for x in days)
          + f"{'mean':>10}{'all neg?':>10}{'all pos?':>10}")
    pivot = d.pivot_table(index="hour", columns="date", values="profit",
                          aggfunc="sum").reindex(columns=days).fillna(0)
    for hr, row in pivot.iterrows():
        vals = [row[c] for c in days]
        allneg = all(v < 0 for v in vals)
        allpos = all(v > 0 for v in vals)
        print(f"{hr:02d}:00 " + "".join(f"{v:>12.2f}" for v in vals)
              + f"{np.mean(vals):>10.2f}{'YES' if allneg else '-':>10}"
              f"{'YES' if allpos else '-':>10}")

    print()
    print("=" * 96)
    print("CONCENTRATION — how much of the result is one day?")
    print("=" * 96)
    tot = d.profit.sum()
    for day in days:
        sub = d[d.date == day]
        print(f"  {day}  {len(sub):>5} trades  {sub.profit.sum():>+9.2f}  "
              f"{100*sub.profit.sum()/tot:>7.1f}% of net")
    print(f"  total             {len(d):>5}          {tot:>+9.2f}")

    print()
    print("=" * 96)
    print("HOURS NEGATIVE ON ALL 3 DAYS (the only defensible cut)")
    print("=" * 96)
    bad = []
    good = []
    for hr, row in pivot.iterrows():
        vals = [row[c] for c in days]
        if all(v < 0 for v in vals):
            bad.append((hr, np.mean(vals), sum(vals)))
        if all(v > 0 for v in vals):
            good.append((hr, np.mean(vals), sum(vals)))

    print(f"  {'hour':<7}{'mean/day':>12}{'total':>10}")
    for hr, m, t in bad:
        print(f"  {hr:02d}:00  {m:>12.2f}{t:>10.2f}")
    print(f"  -> {len(bad)} hours consistently lose")

    print()
    print("  HOURS POSITIVE ON ALL 3 DAYS")
    print(f"  {'hour':<7}{'mean/day':>12}{'total':>10}")
    for hr, m, t in good:
        print(f"  {hr:02d}:00  {m:>12.2f}{t:>10.2f}")
    print(f"  -> {len(good)} hours consistently profit")

    if bad or good:
        keep = d[d.hour.isin([h for h, _, _ in good])]
        drop = d[d.hour.isin([h for h, _, _ in bad])]
        print()
        print("=" * 96)
        print("WHAT-IF on the 3-day window")
        print("=" * 96)
        print(f"  trade everything                    {d.profit.sum():>+9.2f}"
              f"  ({len(d)} trades)")
        print(f"  drop the always-negative hours      "
              f"{d.profit.sum() - drop.profit.sum():>+9.2f}"
              f"  ({len(d)-len(drop)} trades)")
        print(f"  trade ONLY the always-positive hours {keep.profit.sum():>+8.2f}"
              f"  ({len(keep)} trades)")

    # per-direction per-hour stability
    print()
    print("=" * 96)
    print("DIRECTIONAL ASYMMETRY (3-day totals)")
    print("=" * 96)
    for side in ("BUY", "SELL"):
        s = d[d.direction == side]
        print(f"  {side:<5} n={len(s):>5}  net={s.profit.sum():>+9.2f}  "
              f"win%={100*(s.profit>0).mean():>5.1f}  "
              f"PF={s[s.profit>0].profit.sum()/abs(s[s.profit<=0].profit.sum()):.2f}")


if __name__ == "__main__":
    main()
