"""Is the recent hourly pattern stable, or noise like last time?

Also examines the 197 trades that lost between -2 and -5 (not full stops):
those are the 'small loss' cases where the stop never reached breakeven.
"""
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
d = pd.read_csv(ROOT / "analysis" / "vantage2" / "oco_trades.csv")
d = d.drop_duplicates(subset=["ticket", "closed_at"])
d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
d["closed_at"] = pd.to_datetime(d["closed_at"], format="%Y.%m.%d %H:%M:%S")
d["hour"] = d.opened_at.dt.hour
d["date"] = d.opened_at.dt.date
d["mfe"] = (d.peak - d.entry).abs() / 0.10
d = d[d.date.astype(str).isin(["2026-12-07", "2026-12-08"])]   # 12-04 is broken

pivot = d.pivot_table(index="hour", columns="date", values="profit",
                      aggfunc="sum").fillna(0)
days = list(pivot.columns)

print("=" * 88)
print("HOUR STABILITY on the two clean days (12-04 excluded: only 31% win)")
print("=" * 88)
print(f"{'hour':<7}" + "".join(f"{str(x)[5:]:>11}" for x in days)
      + f"{'total':>10}  stable?")
stable_neg, stable_pos = [], []
for hr, row in pivot.iterrows():
    vals = [row[c] for c in days]
    total = sum(vals)
    if all(v < 0 for v in vals):
        tag = "NEG both"; stable_neg.append(hr)
    elif all(v > 0 for v in vals):
        tag = "POS both"; stable_pos.append(hr)
    else:
        tag = "mixed"
    print(f"{hr:02d}:00 " + "".join(f"{v:>11.2f}" for v in vals)
          + f"{total:>10.2f}  {tag}")

print(f"\n  stable negative: {stable_neg}")
print(f"  stable positive: {stable_pos}")
print(f"  mixed (noise):   {sorted(set(pivot.index) - set(stable_neg) - set(stable_pos))}")

if stable_neg:
    keep = d[~d.hour.isin(stable_neg)]
    drop = d[d.hour.isin(stable_neg)]
    print(f"\n  all trades          {d.profit.sum():>+9.2f}  ({len(d)})")
    print(f"  drop stably-neg     {keep.profit.sum():>+9.2f}  ({len(keep)})")
    print(f"  those hours alone   {drop.profit.sum():>+9.2f}  ({len(drop)})")

print()
print("=" * 88)
print("THE 'SMALL LOSS' PROBLEM — trades closing between -2 and -5")
print("=" * 88)
small = d[(d.profit < -2) & (d.profit > -5)]
full = d[d.profit <= -5]
print(f"  full stops (-5.00)      n={len(full):>5}  sum={full.profit.sum():>+9.2f}")
print(f"  partial (-5..-2)        n={len(small):>5}  sum={small.profit.sum():>+9.2f}"
      f"   avg={small.profit.mean():.2f}")
print()
print("  For the partial losers, did the trail ever activate?")
print(f"    median MFE          {small.mfe.median():.1f} pips")
print(f"    MFE >= 2 (activated) {100*(small.mfe>=2).mean():.0f}%")
print(f"    final SL vs entry:")
for side in ("BUY", "SELL"):
    q = small[small.direction == side]
    if not len(q):
        continue
    delta = ((q.final_sl - q.entry) / 0.10) * (1 if side == "BUY" else -1)
    print(f"      {side:<5} n={len(q):>4}  median {delta.median():>+6.1f} pips "
          f"from entry   (positive = stop was in profit)")

print()
print("  These are trades where the stop ended up SHORT of breakeven.")
print("  With the breakeven lock deployed they would have exited at 0.00,")
print("  turning this bucket into ~0 instead of a loss.")
print(f"  money recoverable by breakeven lock: ~{abs(small.profit.sum()):.2f}")

print()
print("=" * 88)
print("DIRECTION x HOUR (two clean days) — is SELL the problem everywhere?")
print("=" * 88)
tot = {"BUY": 0.0, "SELL": 0.0}
for side in ("BUY", "SELL"):
    s = d[d.direction == side]
    pf = s[s.profit > 0].profit.sum() / abs(s[s.profit <= 0].profit.sum() or 1)
    tot[side] = s.profit.sum()
    print(f"  {side:<5} n={len(s):>5}  net={s.profit.sum():>+9.2f}  "
          f"win%={100*(s.profit>0).mean():>5.1f}  PF={pf:>5.2f}")
print(f"\n  SELL is {abs(tot['SELL'])/max(1e-9,abs(tot['BUY']+tot['SELL']))*100:.0f}%"
      f" of the swing between the two sides.")
