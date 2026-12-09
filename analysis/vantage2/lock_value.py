"""What would the breakeven lock actually have saved, per day?

A trade is 'lock-recoverable' if it closed at a loss but its MFE reached
trail_activation (2 pips) - i.e. the trail engaged and then the stop was left
short of breakeven. With the lock the stop would have been parked at entry.
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
d = pd.read_csv(ROOT / "analysis" / "vantage2" / "oco_trades.csv")
d = d.drop_duplicates(subset=["ticket", "closed_at"])
d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
d["date"] = d.opened_at.dt.date
d["mfe"] = (d.peak - d.entry).abs() / 0.10
d["sl_vs_entry"] = ((d.final_sl - d.entry) / 0.10) * d.direction.map(
    {"BUY": 1, "SELL": -1})

print("=" * 92)
print("PARTIAL LOSSES — trades that lost but were never a full stop")
print("=" * 92)
print(f"{'date':<12}{'n':>6}{'sum $':>10}{'mfe>=2':>9}"
      f"{'sl short of BE':>16}{'recoverable $':>15}")
for dt, g in d.groupby("date"):
    partial = g[(g.profit < 0) & (g.profit > -4.99)]
    # stop still on the losing side of entry => lock would have moved it to entry
    short = partial[partial.sl_vs_entry < -0.4]
    print(f"{str(dt):<12}{len(partial):>6}{partial.profit.sum():>10.2f}"
          f"{int((partial.mfe >= 2).sum()):>9}"
          f"{len(short):>16}{-short.profit.sum():>15.2f}")

print()
print("=" * 92)
print("DEC 4 OUTLIERS — losses worse than the -$5.00 stop")
print("=" * 92)
bad = d[d.profit < -5.0]
print(f"  count {len(bad)}   sum {bad.profit.sum():.2f}")
for _, r in bad.iterrows():
    gap_pts = abs(r.exit_price - r.final_sl) / 0.01
    print(f"    {r.opened_at}  {r.direction:<5} entry {r.entry:>8.2f} "
          f"sl {r.final_sl:>8.2f} exit {r.exit_price:>8.2f} "
          f"gap {gap_pts:>6.0f}pts  loss {r.profit:>8.2f}  lots {r.lots}")

print()
print("=" * 92)
print("WHY THE EDGE VANISHED — payoff vs win rate")
print("=" * 92)
print("  The strategy needs:  win% > 1/(1+payoff)")
print()
for label, days in (("Dec 1-3", ["2026-12-01", "2026-12-02", "2026-12-03"]),
                    ("Dec 07", ["2026-12-07"]),
                    ("Dec 08", ["2026-12-08"])):
    g = d[d.date.astype(str).isin(days)]
    if not len(g):
        continue
    w, l = g[g.profit > 0], g[g.profit <= 0]
    payoff = w.profit.mean() / abs(l.profit.mean())
    need = 100 / (1 + payoff)
    got = 100 * len(w) / len(g)
    print(f"  {label:<8} avgW {w.profit.mean():>5.2f}  avgL {l.profit.mean():>6.2f}"
          f"  payoff {payoff:.2f}  need {need:>5.1f}%  got {got:>5.1f}%"
          f"  surplus {got-need:>+6.1f}pp")
