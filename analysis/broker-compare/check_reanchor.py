"""Did ReanchorInitialStop() actually fix the risk variance?"""
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
df = pd.read_csv(ROOT / "analysis" / "broker-compare" / "xm.csv")
df["opened_at"] = pd.to_datetime(df["opened_at"], format="%Y.%m.%d %H:%M:%S")
df["risk"] = (df.initial_sl - df.entry).abs()
df["exit_slip_pts"] = ((df.exit_price - df.final_sl) *
                       df.direction.map({"BUY": -1, "SELL": 1})) / 0.01

# The XM build went live at 16:32 UTC = 18:32 broker time
CUT = pd.Timestamp("2026-12-03 18:32:00")
pre = df[df.opened_at < CUT]
post = df[df.opened_at >= CUT]

for name, d in (("BEFORE fix (<18:32)", pre), ("AFTER fix (>=18:32)", post)):
    if len(d) == 0:
        print(f"\n{name}: no trades")
        continue
    print(f"\n{name}   n={len(d)}")
    print(f"  initial risk  min {d.risk.min():.2f}  median {d.risk.median():.2f}  "
          f"max {d.risk.max():.2f}")
    print(f"  exactly 1.00 : {(d.risk.round(2) == 1.00).sum()}/{len(d)}")
    print(f"  net           {d.profit.sum():+.2f}")
    print(f"  win rate      {100*(d.profit>0).mean():.1f}%")
    los = d[d.profit < 0]
    if len(los):
        print(f"  losers        n={len(los)}  median loss {los.profit.median():.2f}")
        print(f"  worst         {los.profit.min():.2f}")
        print(f"  exit past SL  median {los.exit_slip_pts.median():.0f} pts  "
              f"max {los.exit_slip_pts.max():.0f} pts")

print("\n" + "=" * 60)
print("PER-TRADE AFTER THE FIX")
print("=" * 60)
print(f"{'time':<9}{'dir':<5}{'entry':>9}{'sl':>9}{'risk':>6}"
      f"{'exit':>9}{'past SL':>9}{'p&l':>8}")
for _, r in post.iterrows():
    print(f"{r.opened_at:%H:%M:%S}  {r.direction:<5}{r.entry:>9.2f}{r.final_sl:>9.2f}"
          f"{r.risk:>6.2f}{r.exit_price:>9.2f}"
          f"{r.exit_slip_pts:>+9.0f}{r.profit:>8.2f}")
