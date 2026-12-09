"""Sanity check: does this CSV contain one broker or two?

Vantage  : 100 oz contract, 0.05 lots -> a 10-pip stop loses exactly $5.00
Skyriss  : 1 oz contract,   0.05 lots -> a 10-pip stop loses $0.05
If both appear, the file is contaminated and must be split.
"""
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
d = pd.read_csv(ROOT / "analysis" / "vantage2" / "oco_trades.csv")
d = d.drop_duplicates(subset=["ticket", "closed_at"])
d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
d["date"] = d.opened_at.dt.date

print("=" * 92)
print("LOSS SCALE PER DAY  (a $5 stop means 100oz contract)")
print("=" * 92)
print(f"{'date':<12}{'n':>6}{'lots':>8}{'worst loss':>12}{'n<=-4.99':>10}"
      f"{'n -1..-3':>10}{'n -0.01..-0.2':>16}  verdict")
for dt, g in d.groupby("date"):
    worst = g.profit.min()
    big   = (g.profit <= -4.99).sum()
    mid   = ((g.profit > -3) & (g.profit < -1)).sum()
    tiny  = ((g.profit >= -0.2) & (g.profit < 0)).sum()
    lots  = ",".join(sorted({f"{x:g}" for x in g.lots.unique()}))
    if big > 5:
        v = "100oz (Vantage/XM)"
    elif tiny > 5 and big == 0:
        v = "1oz (Skyriss)"
    else:
        v = "unclear"
    print(f"{str(dt):<12}{len(g):>6}{lots:>8}{worst:>12.2f}{big:>10}{mid:>10}{tiny:>16}  {v}")

print()
print("=" * 92)
print("FIRST / LAST ROW PER DAY")
print("=" * 92)
for dt, g in d.groupby("date"):
    g = g.sort_values("opened_at")
    f, l = g.iloc[0], g.iloc[-1]
    print(f"\n  {dt}  ({len(g)} trades)")
    print(f"    first {f.opened_at}  ticket {f.ticket}  "
          f"{f.direction} {f.entry}  pnl {f.profit:+.2f}")
    print(f"    last  {l.opened_at}  ticket {l.ticket}  "
          f"{l.direction} {l.entry}  pnl {l.profit:+.2f}")
    print(f"    profit values  min {g.profit.min():+.2f}  "
          f"max {g.profit.max():+.2f}  mean {g.profit.mean():+.3f}")
