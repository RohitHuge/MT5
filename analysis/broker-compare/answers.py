"""Answer the three specific questions:
  1. Did the deployed script change vs the Vantage run?
  2. Is the x100 (cent contract) factor responsible?
  3. Why do activated trades still end below entry?
"""
from pathlib import Path
import pandas as pd

PIP = 0.10
ROOT = Path(__file__).resolve().parents[2]

d = pd.read_csv(ROOT / "analysis" / "broker-compare" / "skyriss_today.csv")
d = d.drop_duplicates(subset=["ticket", "closed_at"])
d["dir"] = d.direction.str.strip()
sgn = d["dir"].map({"BUY": 1, "SELL": -1})
d["peak"] = ((d.peak - d.entry) / sgn) / PIP
d["fsl"] = ((d.final_sl - d.entry) / sgn) / PIP
d["exit"] = ((d.exit_price - d.entry) / sgn) / PIP

print("=" * 86)
print("Q3. THE 17 ACTIVATED TRADES WHOSE STOP ENDED BELOW ENTRY")
print("=" * 86)
act = d[(d.peak >= 1) & (d.fsl < -0.5)]
print(f"{'dir':<6}{'entry':>10}{'peak':>8}{'final SL':>10}{'vs entry':>10}"
      f"{'exit':>8}{'p&l':>8}{'reason':>9}")
for _, r in act.iterrows():
    print(f"{r['dir']:<6}{r.entry:>10.2f}{r.peak:>+8.2f}{r.final_sl:>10.2f}"
          f"{r.fsl:>+10.2f}{r.exit:>+8.2f}{r.profit:>8.2f}{r.reason:>9}")
print(f"\n  n={len(act)}   net {act.profit.sum():+.2f} CNT")

print()
print("  Compare: what SHOULD have happened with trail_distance <= trail_activation")
target = d.peak - 3.0     # stop 3 pips behind peak
would = target.clip(upper=None)
print(f"  trades where peak-3 < -10 (i.e. would still hit the full stop): "
      f"{(d.peak - 3.0 < -10).sum()}")

print()
print("=" * 86)
print("Q2. THE CENT-CONTRACT FACTOR — is it the cause?")
print("=" * 86)
print("""
  Vantage : 100 oz contract, account in USD, 0.05 lots
            $1.00 price move x 100 oz x 0.05 = $5.00
  Skyriss : 1 oz contract, account in CNT (cents), 0.02 lots
            $1.00 price move x 1 oz x 0.02 = 0.02 USD = 2 CNT

  Both scale linearly. A 10-pip stop costs:
            Vantage 0.05 lots -> $5.00 on a $102 account  = 4.90%
            Skyriss 0.02 lots -> 2.00 CNT on a 124 CNT acct = 1.61%

  The cent contract makes the DOLLAR amounts 100x smaller, but so is the
  balance. In PERCENTAGE terms Skyriss is the SAFER of the two.
  >>> The x100 factor is NOT the cause of the loss.
""")

print("=" * 86)
print("THE ACTUAL MONEY FLOW, BY TRADE QUALITY")
print("=" * 86)
groups = {
    "never went our way (peak<=0)":      d[d.peak <= 0],
    "barely moved (0<peak<=2)":          d[(d.peak > 0) & (d.peak <= 2)],
    "moved 2-3 pips":                    d[(d.peak > 2) & (d.peak <= 3)],
    "moved 3+ pips":                     d[d.peak > 3],
}
tot = 0
for k, g in groups.items():
    if len(g):
        tot += g.profit.sum()
        print(f"  {k:<34} n={len(g):>3}  net {g.profit.sum():>+8.2f} CNT"
              f"   win {100*(g.profit>0).mean():>5.1f}%")
print(f"  {'TOTAL':<34}        {tot:>+8.2f} CNT")

print()
print("  --> The entire loss sits in trades that moved <= 3 pips,")
print("      and 30 of 93 never moved in our favour at all.")
print("      Those 30 alone account for "
      f"{d[d.peak<=0].profit.sum():+.2f} CNT.")
