"""Match each fill to its intended pending level, and check whether the
breakeven lock actually landed on the entry."""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
df = pd.read_csv(ROOT / "analysis" / "broker-compare" / "skyriss.csv")
df = df.drop_duplicates(subset=["ticket", "closed_at"])
df["dir"] = df.direction.str.strip()

# intended levels hand-matched from the setup-candle journal lines
intended = {
    37261707: ("BUY", 3639.50),
    37261753: ("SELL", 3638.50),
    37261832: ("BUY", 3638.58),
    37261893: ("SELL", 3639.75),
    37261966: ("BUY", 3637.50),
    37262569: ("SELL", 3633.07),
    37262585: ("SELL", 3633.34),
    37262643: ("BUY", 3634.55),
    37262673: ("SELL", 3632.85),
    37262742: ("SELL", 3631.50),
    37262842: ("BUY", 3632.51),
    37262919: ("BUY", 3632.75),
    37264699: ("SELL", 3641.55),
    37264808: ("SELL", 3639.82),
    37264923: ("SELL", 3637.90),
    37264966: ("BUY", 3639.87),
    37265078: ("BUY", 3641.01),
    37265098: ("BUY", 3641.22),
    37265123: ("BUY", 3641.38),
}

print("=" * 96)
print("A. PENDING LEVEL vs ACTUAL FILL  (is the order placed where we asked?)")
print("=" * 96)
print(f"{'ticket':<10}{'dir':<6}{'intended':>10}{'filled':>10}{'slip pts':>10}"
      f"{'favourable?':>13}  {'p&l':>7}")
slips = []
for _, r in df.iterrows():
    t = int(r.ticket)
    if t not in intended:
        continue
    d, lvl = intended[t]
    slip_pts = (r.entry - lvl) / 0.01
    # for a BUY a lower fill is better; for a SELL a higher fill is better
    good = (slip_pts < 0) if d == "BUY" else (slip_pts > 0)
    slips.append((d, slip_pts, good, r.profit))
    print(f"{t:<10}{d:<6}{lvl:>10.2f}{r.entry:>10.2f}{slip_pts:>+10.0f}"
          f"{('better' if good else 'worse'):>13}  {r.profit:>7.2f}")

slip_vals = [abs(s) for _, s, _, _ in slips]
print()
print(f"  fills matched        {len(slips)}")
print(f"  mean |slip|          {sum(slip_vals)/len(slip_vals):.1f} points "
      f"(${sum(slip_vals)/len(slip_vals)*0.01:.2f} of price)")
print(f"  worst                {max(slip_vals):.0f} points")
print(f"  better than level    {sum(1 for _,_,g,_ in slips if g)}/{len(slips)}")
print(f"  worse than level     {sum(1 for _,_,g,_ in slips if not g)}/{len(slips)}")

print()
print("=" * 96)
print("B. DID THE STOP REACH THE ENTRY?  (breakeven lock accuracy)")
print("=" * 96)
print(f"{'ticket':<10}{'dir':<6}{'entry':>10}{'final SL':>10}"
      f"{'vs entry pts':>14}{'protected?':>13}{'p&l':>8}")
bad = 0
for _, r in df.iterrows():
    d = r.dir
    # "protected" means the final stop is at or beyond the entry in our favour
    delta = (r.final_sl - r.entry) / 0.01
    if d == "BUY":
        ok = delta >= -0.5          # SL at or above entry
        label = "YES" if ok else f"{delta:+.0f} BELOW"
    else:
        ok = delta <= 0.5           # SL at or below entry
        label = "YES" if ok else f"{delta:+.0f} ABOVE"
    if not ok:
        bad += 1
    print(f"{int(r.ticket):<10}{d:<6}{r.entry:>10.2f}{r.final_sl:>10.2f}"
          f"{delta:>+14.0f}{label:>13}{r.profit:>8.2f}")

print()
print(f"  trades where the stop did NOT protect entry: {bad}/{len(df)}")
print()
print("  NOTE: a positive 'vs entry' for BUY and negative for SELL means the")
print("  trail had already moved past breakeven - that is good, not a fault.")
