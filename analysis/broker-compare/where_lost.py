"""Where exactly does the Skyriss run lose money? Config + script question."""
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
d["risk"] = (d.initial_sl - d.entry).abs() / PIP

print("=" * 88)
print(f"SKYRISS TODAY   n={len(d)}   net {d.profit.sum():+.2f} CNT")
print("=" * 88)

print("\n--- 1. DID THE TRADE EVER MOVE IN OUR FAVOUR? ---")
print(f"  peak <= 0   (never went our way)      {(d.peak <= 0).sum():>3}"
      f"   {100*(d.peak<=0).mean():>5.1f}%")
print(f"  peak < 1 pip (never reached activation){(d.peak < 1).sum():>3}"
      f"   {100*(d.peak<1).mean():>5.1f}%")
print(f"  peak < 2 pips                          {(d.peak < 2).sum():>3}"
      f"   {100*(d.peak<2).mean():>5.1f}%")
print(f"  peak >= 3 pips                         {(d.peak >= 3).sum():>3}"
      f"   {100*(d.peak>=3).mean():>5.1f}%")
print(f"  median peak                            {d.peak.median():>6.2f} pips")

print("\n--- 2. OUTCOME BY PEAK BUCKET (money where?) ---")
b = pd.cut(d.peak, [-100, 0, 1, 2, 3, 5, 10, 100],
           labels=["<=0", "0-1", "1-2", "2-3", "3-5", "5-10", ">10"])
g = d.groupby(b, observed=False).agg(
    n=("profit", "size"), net=("profit", "sum"),
    win=("profit", lambda s: 100 * (s > 0).mean()))
for i, r in g.iterrows():
    if r.n:
        print(f"  {str(i):<7} n={int(r.n):>3}   net {r.net:>+8.2f}   win {r.win:>5.1f}%")

print("\n--- 3. IS THE STOP RESPECTED, OR DOES IT FILL PAST ITS LEVEL? ---")
# on a stop-out, exit should be ~ final_sl. excess = how far past
d["excess"] = (d.exit - d.fsl) * sgn
stops = d[d.reason.str.strip() == "SL"].copy()
stops["excess"] = (stops.exit - stops.fsl) * stops["dir"].map({"BUY": 1, "SELL": -1})
print(f"  SL exits                 {len(stops)}")
print(f"  filled worse than SL     {(stops.excess < -0.5).sum()}"
      f"   ({100*(stops.excess<-0.5).mean():.0f}%)")
print(f"  median excess            {stops.excess.median():>+6.2f} pips")
print(f"  worst excess             {stops.excess.min():>+6.2f} pips")
print(f"  trades that lost MORE than the 10-pip stop:")
over = d[d.exit < -10.4]
print(f"    {len(over)}   net {over.profit.sum():+.2f} CNT")

print("\n--- 4. WAS THE STOP EVER AT/BEYOND ENTRY? ---")
print(f"  final_sl < entry (below BE)   {(d.fsl < -0.5).sum():>3}")
print(f"  final_sl == entry             {(d.fsl.abs() <= 0.5).sum():>3}")
print(f"  final_sl > entry (locked in)  {(d.fsl > 0.5).sum():>3}")
print()
print("  of the trades that DID activate (peak >= 1 pip):")
act = d[d.peak >= 1]
print(f"    n={len(act)}  final_sl<entry {(act.fsl < -0.5).sum()}  "
      f"==entry {(act.fsl.abs() <= 0.5).sum()}  >entry {(act.fsl > 0.5).sum()}")
print(f"    net of these: {act.profit.sum():+.2f} CNT   win {100*(act.profit>0).mean():.1f}%")

print("\n--- 5. THE SPREAD DRAG, MEASURED ---")
print("  entry is filled at ask (BUY). profit is measured bid - entry.")
print("  so profit starts at MINUS the spread and must climb back through it.")
print(f"  Skyriss spread today 20-31 points = 2.0-3.1 pips")
print(f"  trail_activation = 1.0 pip  -> needs bid > entry + 1 pip,")
print(f"  i.e. price must rise spread(2-3) + 1  =  3-4 pips before ANY trail.")
print(f"  trades whose peak never reached 3 pips: {(d.peak<3).sum()}/{len(d)}")
print(f"  net from those: {d[d.peak<3].profit.sum():+.2f} CNT")

print("\n--- 6. WIN/LOSS SIZE ---")
w = d[d.profit > 0]
l = d[d.profit <= 0]
print(f"  wins   {len(w):>3}  avg {w.profit.mean():>+6.2f}  total {w.profit.sum():>+8.2f}")
print(f"  losses {len(l):>3}  avg {l.profit.mean():>+6.2f}  total {l.profit.sum():>+8.2f}")
payoff = abs(w.profit.mean() / l.profit.mean()) if len(l) else 0
print(f"  payoff {payoff:.2f}:1   needs {100/(1+payoff):.1f}% win   "
      f"actual {100*(d.profit>0).mean():.1f}%")
