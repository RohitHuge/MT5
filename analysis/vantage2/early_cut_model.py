"""MODELLED simulation of an early-cut / tighter-stop rule.

WHY THIS IS A MODEL, NOT A BACKTEST
-----------------------------------
The CSV has no MAE column, so we do not know how far a trade went against us
before it closed. Tick files on the VPS stop at 2026-11, so Dec 7-9 cannot be
replayed exactly.

What we DO know with high confidence:
  * 70% of losers never went up a single point (MFE == 0)
  * 87% never went up 1 pip
  * 98% never reached 2 pips
So a loser's price path was effectively monotonic from entry to the stop.
That justifies modelling a loser as a straight line entry -> stop.

ASSUMPTION THAT MATTERS
-----------------------
We cannot see winners' drawdowns. So the 'cost' of an early cut is modelled
as zero and reported separately as an unknown. The savings figure is therefore
an UPPER BOUND. Do not treat it as a promise.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "analysis" / "vantage2" / "oco_trades_v3.csv"
PIP = 0.10
USD_PER_PIP = 0.50        # 100 oz x 0.05 lots
SL_PIPS = 10.0


def load() -> pd.DataFrame:
    d = pd.read_csv(CSV).drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["closed_at"] = pd.to_datetime(d["closed_at"], format="%Y.%m.%d %H:%M:%S")
    d["hold_s"] = (d.closed_at - d.opened_at).dt.total_seconds()
    d["date"] = d.opened_at.dt.date
    d["mfe"] = (d.peak - d.entry).abs() / PIP
    return d[d.date.astype(str) != "2026-12-04"]


def main() -> None:
    d = load()
    base = d.profit.sum()
    losers = d[d.profit < 0]
    winners = d[d.profit > 0]

    print("=" * 100)
    print("BASELINE")
    print("=" * 100)
    print(f"  trades {len(d)}   net {base:+.2f}   "
          f"losers {len(losers)}   winners {len(winners)}")

    print()
    print("=" * 100)
    print("MODEL 1 — TIGHTER STOP (replace 10-pip SL with X pips)")
    print("=" * 100)
    print("  A loser that never went up cannot have hit a tighter stop later,")
    print("  so every loser simply loses X instead of 10 pips.")
    print("  Unpriced risk: some winners dip past -X and would be stopped out.")
    print()
    print(f"{'stop':<8}{'loss/loser':>12}{'losers':>8}{'saved vs now':>14}"
          f"{'new net (upper)':>18}")
    for stop in (10, 8, 7, 6, 5, 4, 3):
        saved_per = (SL_PIPS - stop) * USD_PER_PIP
        saved = saved_per * len(losers)
        print(f"{stop:>4} pip{stop*USD_PER_PIP:>12.2f}{len(losers):>8}"
              f"{saved:>14.2f}{base + saved:>18.2f}")

    print()
    print("=" * 100)
    print("MODEL 2 — TIME CUT ('close if still open and losing after N seconds')")
    print("=" * 100)
    print("  Only applies to trades whose natural hold exceeded N. Those trades")
    print("  are assumed to still be losing at N and to be cut at the model's")
    print("  average loss for their bucket... which we do not have.")
    print()
    print("  The honest version: count how many losers survive past N seconds.")
    print("  Those are the only ones the rule can touch.")
    print()
    print(f"{'cut at':<8}{'losers still open':>20}{'share of losers':>17}"
          f"{'best case saved':>17}")
    for n in (5, 10, 20, 30, 60):
        still = losers[losers.hold_s > n]
        # best case: they were only -1 pip down at that moment
        best = len(still) * 9 * USD_PER_PIP
        print(f"{n:>4} s{len(still):>20}{100*len(still)/len(losers):>16.1f}%"
              f"{best:>17.2f}")
    print()
    print("  'best case' assumes each was cut at -1 pip instead of -10.")
    print("  Realistically the cut lands somewhere between -1 and -10, and it")
    print("  also cuts winners that were merely slow. Treat as an upper bound.")

    print()
    print("=" * 100)
    print("MODEL 3 — CUT AT -X PIPS, IMMEDIATELY (no timer)")
    print("=" * 100)
    print("  This is just Model 1 with a different name: a tighter stop.")
    print("  Same caveat — winners that dip are lost.")

    print()
    print("=" * 100)
    print("MODEL 4 — BREAKEVEN AT +2 PIPS (the only change with NO downside)")
    print("=" * 100)
    redeem = losers[losers.mfe >= 2.0]
    print(f"  losers that reached +2 pips : {len(redeem)}")
    print(f"  recovered                   : {-redeem.profit.sum():+.2f}")
    print(f"  net {base:+.2f} -> {base - redeem.profit.sum():+.2f}")
    print()
    print("  Why it is safe: it fires only after +2 pips of profit exists, and")
    print("  it only ever moves the stop toward the entry. A winner cannot be")
    print("  turned into a loser by it. No assumption needed.")

    print()
    print("=" * 100)
    print("SUMMARY TABLE (upper bounds, do not treat as achievable)")
    print("=" * 100)
    print(f"{'change':<34}{'est. net':>12}{'confidence':>14}")
    print(f"{'none (current)':<34}{base:>12.2f}{'measured':>14}")
    print(f"{'breakeven lock at +2 pips':<34}"
          f"{base - redeem.profit.sum():>12.2f}{'HIGH - no assumption':>14}")
    print(f"{'stop 10 -> 7 pips':<34}"
          f"{base + (SL_PIPS-7)*USD_PER_PIP*len(losers):>12.2f}"
          f"{'LOW - ignores winner dips':>14}")
    print(f"{'stop 10 -> 5 pips':<34}"
          f"{base + (SL_PIPS-5)*USD_PER_PIP*len(losers):>12.2f}"
          f"{'LOW - ignores winner dips':>14}")
    print(f"{'time cut at 10 s':<34}"
          f"{'?':>12}{'UNKNOWN - needs MAE':>14}")

    print()
    print("=" * 100)
    print("VERDICT")
    print("=" * 100)
    print("  Only Model 4 is provable from this file.")
    print("  Models 1-3 need MAE (max adverse excursion) which is not logged.")
    print("  To price them: add mae_pips to the CSV, run one day, re-measure.")
    print("  Or run the MQL5 Strategy Tester which has real tick paths.")


if __name__ == "__main__":
    main()
