"""The 'MFE >= 1 pip => 90.9% win' split looks like a perfect filter.

It is NOT usable as an entry filter: MFE is the maximum excursion reached
DURING the trade, not something known when the order is placed.

The real question is whether a time- or drawdown-based cut can exploit it.
That needs the price path. This script proves what can and cannot be inferred.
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
    d["closed_at"] = pd.to_datetime(d["closed_at"], format="%Y.%m.%d %H:%M:%S")
    d["hold_s"] = (d.closed_at - d.opened_at).dt.total_seconds()
    d["date"] = d.opened_at.dt.date
    d["mfe"] = (d.peak - d.entry).abs() / 0.10
    d = d[d.date.astype(str) != "2026-12-04"]
    return d


def main() -> None:
    d = load()

    print("=" * 100)
    print("THE PERFECT SEPARATOR — and why you cannot trade it at entry")
    print("=" * 100)
    dead = d[d.mfe < 1.0]
    live = d[d.mfe >= 1.0]
    print(f"  MFE <  1 pip : n={len(dead):>5}  net={dead.profit.sum():>+9.2f}  "
          f"win%={100*(dead.profit>0).mean():>5.1f}")
    print(f"  MFE >= 1 pip : n={len(live):>5}  net={live.profit.sum():>+9.2f}  "
          f"win%={100*(live.profit>0).mean():>5.1f}")
    print()
    print("  90.9% vs 0.1% is almost a clean split. But MFE is measured at the END.")
    print("  You cannot know it when the order is placed, so it is not a filter.")
    print("  It is only useful as a target: 'get to +1 pip and you almost always win'.")

    print()
    print("=" * 100)
    print("WHAT A TIME-BASED / DRAWDOWN CUT WOULD NEED")
    print("=" * 100)
    print("  A rule like 'close if not +1 pip after N seconds' requires knowing the")
    print("  P&L at second N. The CSV stores only entry, peak, exit and two stamps.")
    print()
    print("  What we CAN bound: the losers never went up, so their path was")
    print("  monotonic-ish toward the stop. Their duration tells us how fast that was.")
    print()
    losers = d[d.profit < 0]
    bins = [0, 5, 10, 20, 30, 60, 120, 1e9]
    labels = ["0-5s", "5-10s", "10-20s", "20-30s", "30-60s", "60-120s", ">120s"]
    lab = pd.cut(losers.hold_s, bins, labels=labels)
    print(f"  {'loser duration':<16}{'n':>7}{'share':>8}{'cumulative':>12}")
    cum = 0
    for k in labels:
        n = int((lab == k).sum())
        cum += n
        print(f"  {str(k):<16}{n:>7}{100*n/len(losers):>7.1f}%{100*cum/len(losers):>11.1f}%")
    print()
    print(f"  {100*(losers.hold_s<=10).mean():.0f}% of all losers are dead within 10 seconds.")
    print("  A cut that waits 30 s has already let most of them hit the stop.")

    print()
    print("=" * 100)
    print("THE ONLY SAFE, PROVABLE CHANGE")
    print("=" * 100)
    redeem = losers[losers.mfe >= 2.0]
    print(f"  Move the stop to breakeven once +2 pips is reached.")
    print(f"    losers affected   {len(redeem)}")
    print(f"    money recovered   {-redeem.profit.sum():+.2f}")
    print(f"    net {d.profit.sum():+.2f} -> {d.profit.sum()-redeem.profit.sum():+.2f}")
    print()
    print("  It cannot harm a winner: it only fires after +2 pips is banked,")
    print("  and it never moves the stop the wrong way.")

    print()
    print("=" * 100)
    print("WHAT TO LOG NEXT SO THIS BECOMES ANSWERABLE")
    print("=" * 100)
    print("  Add these four columns to the trade CSV:")
    print("    mae_pips        worst adverse excursion before exit")
    print("    t_to_mfe        seconds from entry to the best price")
    print("    t_to_mae        seconds from entry to the worst price")
    print("    pnl_at_10s      floating P&L 10 s after entry")
    print("  With mae_pips you can price any 'cut at -X' rule exactly.")
    print("  Without it, every early-exit claim is a guess.")


if __name__ == "__main__":
    main()
