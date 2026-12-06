"""Why is Skyriss losing when Vantage made money?

Everything is converted to PIPS so the two brokers are comparable despite
different lot sizes (0.02/0.05) and contract sizes (1 oz vs 100 oz).

1 pip = $0.10 of gold price on both brokers.
Exit slippage, locked-in loss at the stop, and the payoff ratio are all
measured, not assumed.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

PIP = 0.10
ROOT = Path(__file__).resolve().parents[2]


def load(name: str) -> pd.DataFrame:
    d = pd.read_csv(ROOT / "analysis" / "broker-compare" / f"{name}.csv")
    d = d.drop_duplicates(subset=["ticket", "closed_at"])
    d["dir"] = d.direction.str.strip()
    # everything in pips
    d["risk_pips"]  = (d.initial_sl - d.entry).abs() / PIP
    d["final_pips"] = ((d.final_sl - d.entry) /
                       d["dir"].map({"BUY": 1, "SELL": -1})) / PIP
    d["peak_pips"]  = ((d.peak - d.entry) /
                       d["dir"].map({"BUY": 1, "SELL": -1})) / PIP
    d["exit_pips"]  = ((d.exit_price - d.entry) /
                       d["dir"].map({"BUY": 1, "SELL": -1})) / PIP
    # P&L in pips (per 1.0 lot equivalent) - use profit/|...| is messy because
    # contract differs, so derive from price movement instead
    d["pnl_pips"]   = d.exit_pips
    d["win"]        = d.profit > 0
    return d


def summary(d: pd.DataFrame, label: str) -> None:
    w = d[d.win]
    l = d[~d.win]
    aw = w.pnl_pips.mean() if len(w) else 0
    al = l.pnl_pips.mean() if len(l) else 0
    payoff = abs(aw / al) if al else float("inf")
    need = 100 / (1 + payoff) if payoff else 0

    print(f"\n{'='*92}")
    print(f"{label}   n={len(d)}")
    print(f"{'='*92}")
    print(f"  win rate                 {100*d.win.mean():>7.1f} %")
    print(f"  avg win                  {aw:>+7.2f} pips   (${aw*PIP:>+6.2f} of price)")
    print(f"  avg loss                 {al:>+7.2f} pips")
    print(f"  payoff ratio             {payoff:>7.2f} : 1")
    print(f"  win rate needed          {need:>7.1f} %")
    gap = 100*d.win.mean() - need
    print(f"  --> {'SHORT by' if gap < 0 else 'surplus'}          {abs(gap):>7.1f} pp")

    print()
    print(f"  trades where the final stop was BETTER than entry: "
          f"{(d.final_pips > 0.5).sum():>3} / {len(d)}  "
          f"({100*(d.final_pips > 0.5).mean():.0f}%)")
    print(f"  trades where the final stop was WORSE than entry : "
          f"{(d.final_pips < -0.5).sum():>3} / {len(d)}  "
          f"({100*(d.final_pips < -0.5).mean():.0f}%)")
    print(f"  trades stopped exactly at entry                  : "
          f"{(d.final_pips.abs() <= 0.5).sum():>3} / {len(d)}")

    print()
    print(f"  median peak reached      {d.peak_pips.median():>7.2f} pips")
    print(f"  mean peak reached        {d.peak_pips.mean():>7.2f} pips")
    print(f"  trades reaching 1 pip    {100*(d.peak_pips>=1).mean():>7.1f} %")
    print(f"  trades reaching 3 pips   {100*(d.peak_pips>=3).mean():>7.1f} %")
    print(f"  trades reaching 5 pips   {100*(d.peak_pips>=5).mean():>7.1f} %")
    print(f"  trades reaching 10 pips  {100*(d.peak_pips>=10).mean():>7.1f} %")


def main() -> None:
    sk = load("skyriss")
    va = load("vantage")

    print("#" * 92)
    print("# WHY DOES SKYRISS LOSE WHEN VANTAGE EARNED?")
    print("#" * 92)

    summary(va, "VANTAGE  (the run that made +$394.90)")
    summary(sk, "SKYRISS  (the run that lost)")

    # ----------------------------------------------------------------
    print(f"\n{'='*92}")
    print("CONFIG THAT WAS ACTUALLY USED")
    print("=" * 92)
    print("""
  Vantage run                      Skyriss run
  ---------------------------      ---------------------------
  trail_activation  2 pips          trail_activation  1 pips
  trail_distance    2 pips          trail_distance    3 pips
  trail_step        ?               trail_step        2 pips
  initial_sl       10 pips          initial_sl       10 pips
  lots             0.05 -> varies   lots             0.02 -> 0.05 (changed mid-run)

  *** The critical difference:
      Vantage :  trail_distance (2) == trail_activation (2)
                 -> at activation peak = entry+2, stop = entry+2-2 = ENTRY
      Skyriss :  trail_distance (3)  > trail_activation (1)
                 -> at activation peak = entry+1, stop = entry+1-3 = entry-2
                 -> the first trail step locks in a 2-pip LOSS by design
""")

    # ----------------------------------------------------------------
    print("=" * 92)
    print("WHAT THE STOP ACTUALLY DID, TRADE BY TRADE")
    print("=" * 92)
    for label, d in (("VANTAGE", va), ("SKYRISS", sk)):
        print(f"\n  {label}")
        print(f"  {'dir':<6}{'peak':>8}{'final SL vs entry':>20}{'exit vs entry':>16}{'p&l':>9}")
        for _, r in d.head(20 if label == "SKYRISS" else 12).iterrows():
            print(f"  {r['dir']:<6}{r.peak_pips:>+8.2f}{r.final_pips:>+20.2f}"
                  f"{r.exit_pips:>+16.2f}{r.profit:>+9.2f}")

    # ----------------------------------------------------------------
    print(f"\n{'='*92}")
    print("IF THE STOP HAD REACHED ENTRY (counterfactual, pips per trade)")
    print("=" * 92)
    for label, d in (("SKYRISS", sk), ("VANTAGE", va)):
        losers = d[d.pnl_pips < 0]
        bad_stop = losers[losers.final_pips < -0.5]
        print(f"\n  {label}")
        print(f"    losing trades                         {len(losers):>4}")
        print(f"    ...whose stop sat BEYOND entry        {len(bad_stop):>4}"
              f"   ({100*len(bad_stop)/max(len(losers),1):.0f}% of losers)")
        if len(bad_stop):
            print(f"    median stop distance beyond entry     "
                  f"{bad_stop.final_pips.median():>+7.2f} pips")
            recovered = -bad_stop.final_pips.sum()
            print(f"    pips lost purely to that gap          "
                  f"{recovered:>+7.2f} pips")
            actual = bad_stop.pnl_pips.sum()
            print(f"    their actual total p&l                {actual:>+7.2f} pips")
            print(f"    would have been (stop at entry)       "
                  f"{actual + recovered:>+7.2f} pips")
        # whole-dataset counterfactual
        fix = d.copy()
        mask = fix.final_pips < -0.5
        fix.loc[mask, "pnl_pips"] = fix.loc[mask, "pnl_pips"] - fix.loc[mask, "final_pips"]
        print(f"\n    whole set actual                      "
              f"{d.pnl_pips.sum():>+7.2f} pips")
        print(f"    whole set if every stop reached entry "
              f"{fix.pnl_pips.sum():>+7.2f} pips")


if __name__ == "__main__":
    main()
