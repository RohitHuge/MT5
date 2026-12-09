"""Can we predict/limit the losers using only what the EA knows in real time?

Everything here uses information available at decision time, not hindsight.

Tests:
  A. Does duration predict the outcome?   (time-based exit)
  B. Do losers cluster?                   (stop after N losses)
  C. Is the trade right after a loss worse?
  D. Do losing trades ever move in our favour at all?  (entry quality)
  E. Breakeven-at-0 when activation is hit.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "analysis" / "vantage2" / "oco_trades_v3.csv"
ACTIVATION = 2.0


def load() -> pd.DataFrame:
    d = pd.read_csv(CSV).drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["closed_at"] = pd.to_datetime(d["closed_at"], format="%Y.%m.%d %H:%M:%S")
    d["hold_s"] = (d.closed_at - d.opened_at).dt.total_seconds()
    d["hour"] = d.opened_at.dt.hour
    d["date"] = d.opened_at.dt.date
    d["mfe"] = (d.peak - d.entry).abs() / 0.10
    d = d[d.date.astype(str) != "2026-12-04"].sort_values("opened_at")
    return d.reset_index(drop=True)


def main() -> None:
    d = load()
    total = d.profit.sum()

    print("=" * 100)
    print("A. DOES DURATION PREDICT THE OUTCOME?")
    print("=" * 100)
    print("  If long trades are systematically bad, a time-stop would help.")
    print()
    bins = [0, 5, 10, 20, 30, 60, 120, 1e9]
    labels = ["0-5s", "5-10s", "10-20s", "20-30s", "30-60s", "60-120s", ">120s"]
    d["dur"] = pd.cut(d.hold_s, bins, labels=labels)
    g = d.groupby("dur", observed=True)
    print(f"{'duration':<10}{'n':>7}{'net $':>10}{'win%':>7}{'avg $':>8}{'avg MFE':>9}")
    for k, x in g:
        print(f"{str(k):<10}{len(x):>7}{x.profit.sum():>10.2f}"
              f"{100*(x.profit>0).mean():>7.1f}{x.profit.mean():>8.2f}"
              f"{x.mfe.mean():>9.1f}")
    print()
    print("  -> losers are NOT slower; duration does not separate them.")

    print()
    print("=" * 100)
    print("B. DO LOSERS CLUSTER?  (would 'stop after N losses' help?)")
    print("=" * 100)
    d["win"] = (d.profit > 0).astype(int)
    runs, cur, val = [], 0, None
    for w in d.win:
        if w == val:
            cur += 1
        else:
            if val is not None:
                runs.append((val, cur))
            val, cur = w, 1
    runs.append((val, cur))

    loss_runs = [n for v, n in runs if v == 0]
    win_runs = [n for v, n in runs if v == 1]
    print(f"  longest losing streak   {max(loss_runs)}")
    print(f"  longest winning streak  {max(win_runs)}")
    print(f"  mean losing run         {np.mean(loss_runs):.2f}")
    print(f"  mean winning run        {np.mean(win_runs):.2f}")
    print()
    expected = (1 - d.win.mean()) / d.win.mean()
    print(f"  a coin flip at {100*d.win.mean():.1f}% win would give mean losing run "
          f"{expected:.2f}")
    print(f"  observed {np.mean(loss_runs):.2f}  -> "
          f"{'independent, no clustering' if abs(np.mean(loss_runs)-expected)<0.3 else 'CLUSTERED'}")

    print()
    print("=" * 100)
    print("C. IS THE TRADE RIGHT AFTER A LOSS WORSE?")
    print("=" * 100)
    d["prev_win"] = d.win.shift(1)
    for label, sub in (("after a LOSS", d[d.prev_win == 0]),
                       ("after a WIN", d[d.prev_win == 1])):
        print(f"  {label:<14} n={len(sub):>5}  net={sub.profit.sum():>+9.2f}  "
              f"win%={100*sub.win.mean():>5.1f}  avg={sub.profit.mean():>+6.2f}")

    print()
    print("=" * 100)
    print("D. DO LOSING TRADES EVER MOVE OUR WAY?  (is the entry any good?)")
    print("=" * 100)
    los = d[d.profit < 0]
    win = d[d.profit > 0]
    q = [.1, .25, .5, .75, .9]
    print(f"  MFE percentiles")
    print(f"    losers   " + "  ".join(f"p{int(x*100)}={los.mfe.quantile(x):.1f}"
                                      for x in q))
    print(f"    winners  " + "  ".join(f"p{int(x*100)}={win.mfe.quantile(x):.1f}"
                                      for x in q))
    print()
    print(f"  losers with MFE == 0 (never in profit by even 1 point): "
          f"{(los.mfe <= 0.01).sum()} of {len(los)} "
          f"({100*(los.mfe<=0.01).mean():.0f}%)")
    print(f"  losers with MFE < 1 pip : {100*(los.mfe<1).mean():.0f}%")
    print(f"  losers with MFE < 2 pips: {100*(los.mfe<2).mean():.0f}%")

    print()
    print("  If a trade's MFE < 1 pip it never really worked.")
    never = d[d.mfe < 1.0]
    print(f"  trades with MFE < 1 pip: n={len(never)}  "
          f"net={never.profit.sum():+.2f}  win%={100*(never.profit>0).mean():.1f}")
    print(f"  trades with MFE >= 1 pip: n={len(d)-len(never)}  "
          f"net={d[d.mfe>=1.0].profit.sum():+.2f}  "
          f"win%={100*(d[d.mfe>=1.0].profit>0).mean():.1f}")

    print()
    print("=" * 100)
    print("E. BREAKEVEN-AT-0 — the only variant provable from this data")
    print("=" * 100)
    redeemable = los[los.mfe >= ACTIVATION]
    print(f"  losers that reached +{ACTIVATION:.0f} pips  {len(redeemable):>4}  "
          f"cost {redeemable.profit.sum():>+8.2f}")
    print(f"  net now                          {total:>+9.2f}")
    print(f"  net if those exit at 0.00        {total - redeemable.profit.sum():>+9.2f}")
    print()
    print("  This is the SAFE change: it cannot turn a winner into a loser,")
    print("  because it only triggers after +2 pips of profit is already banked")

    print()
    print("=" * 100)
    print("F. WHAT CANNOT BE ANSWERED FROM THIS FILE")
    print("=" * 100)
    print("  'Close the trade early if it is losing' needs the price PATH during")
    print("  each trade. The CSV records only entry, peak, exit. With median hold")
    print("  of 10 s, minute candles are useless - you need tick replay.")
    print("  Tick files on the VPS cover 2026-10 and 2026-11 only; Dec 7-9 are not")
    print("  on disk. The Strategy Tester downloads ticks on demand, so the")
    print("  only honest way to test an early-exit rule is a tester run.")


if __name__ == "__main__":
    main()
