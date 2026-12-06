"""What trail distance actually works? Simulate on real recorded peaks.

Units (verified in code):
  Pip()        = pip_points * _Point = 10 * 0.01 = $0.10
  1 pip        = $0.10 of price
  P&L per pip  = $0.10 * 100 oz * lots
               = $0.50 per pip at 0.05 lots   (so 10 pips = $5.00 = a full stop)

Every trade records `peak` = the most favourable price reached before exit.
For a BUY that is the highest bid; for a SELL the lowest ask. So:

  MFE (max favourable excursion) = |peak - entry| / $0.10   [pips]

A trailing stop at distance D, engaging at activation A, exits at:
  - MFE - D  pips, once MFE >= A        (retraced D from the peak)
  - -initial_sl (10 pips) if MFE < A    (never trailed, hit the stop)

This is an approximation - it cannot reproduce wick order or exit slippage,
but it answers "how wide must the trail be" using real market excursions.
"""
from pathlib import Path
import pandas as pd

PIP = 0.10
INITIAL_SL_PIPS = 10.0
LOTS = 0.05
USD_PER_PIP = PIP * 100 * LOTS   # 0.50 at 0.05 lots

ROOT = Path(__file__).resolve().parents[2]


def load(name: str) -> pd.DataFrame:
    p = ROOT / "analysis" / "broker-compare" / f"{name}.csv"
    d = pd.read_csv(p).drop_duplicates(subset=["ticket", "closed_at"])
    d["mfe_pips"] = (d.peak - d.entry).abs() / PIP
    return d


def simulate(df: pd.DataFrame, dist: float, act: float):
    """Return (net_usd, trades, win_pct) for a given trail distance/activation."""
    mfe = df.mfe_pips.values
    pnl = []
    for m in mfe:
        if m >= act:
            # trailed: stop sits D behind the peak
            p = m - dist
            p = max(p, -INITIAL_SL_PIPS)      # initial stop still caps the loss
        else:
            # never trailed - assume the initial stop did the work
            p = -INITIAL_SL_PIPS
        pnl.append(p)
    pnl = pd.Series(pnl)
    usd = pnl * USD_PER_PIP
    return usd.sum(), int((usd > 0).sum()), 100.0 * (usd > 0).mean()


def main() -> None:
    xm = load("xm")
    va = load("vantage")

    print("=" * 84)
    print("UNIT CHECK")
    print("=" * 84)
    print(f"  Pip()          $0.10            (pip_points 10 x point 0.01)")
    print(f"  initial_sl     {INITIAL_SL_PIPS:.0f} pips = ${INITIAL_SL_PIPS*USD_PER_PIP:.2f}"
          f"   <- matches the -$5.00 losses in the log")
    print(f"  trailing now   2 pips = $0.20")
    print()
    print(f"  XM median spread $0.26 = 2.6 pips")
    print(f"  current trail    $0.20 = 2.0 pips   -> 0.77 x spread  (inside it)")
    print()
    print("  MY EARLIER FIGURE WAS WRONG: I wrote '60-80 pips = $0.60-0.80'.")
    print("  60-80 pips is actually $6.00-8.00 - a 10x arithmetic slip.")
    print("  The right scale for '2.5-3x spread' is 7-8 pips, not 60-80.")

    print("\n" + "=" * 84)
    print(f"SIMULATION ON VANTAGE ({len(va)} real trades, recorded peaks)")
    print("=" * 84)
    print(f"{'trail':>6}{'act':>6}{'x spread':>10}{'net $':>11}{'wins':>8}{'win%':>8}")
    for dist in (2, 3, 5, 6, 7, 8, 10, 12, 15, 20, 30):
        act = max(2.0, dist * 0.5)
        net, wins, wp = simulate(va, dist, act)
        print(f"{dist:>6}{act:>6.0f}{dist/2.6:>9.1f}x{net:>11.2f}{wins:>8}{wp:>7.1f}%")

    print("\n" + "=" * 84)
    print(f"SAME SIMULATION ON XM ({len(xm)} real trades)")
    print("=" * 84)
    print(f"{'trail':>6}{'act':>6}{'x spread':>10}{'net $':>11}{'wins':>8}{'win%':>8}")
    for dist in (2, 3, 5, 6, 7, 8, 10, 12, 15, 20, 30):
        act = max(2.0, dist * 0.5)
        net, wins, wp = simulate(xm, dist, act)
        print(f"{dist:>6}{act:>6.0f}{dist/2.6:>9.1f}x{net:>11.2f}{wins:>8}{wp:>7.1f}%")

    print("\n" + "=" * 84)
    print("HOW FAR DO TRADES ACTUALLY RUN?  (MFE distribution)")
    print("=" * 84)
    for label, d in (("Vantage", va), ("XM", xm)):
        q = d.mfe_pips.quantile([.25, .5, .75, .9, .95, .99])
        print(f"\n  {label}  n={len(d)}")
        for k, v in q.items():
            print(f"    p{int(k*100):<3}  {v:>7.1f} pips   (${v*USD_PER_PIP:>6.2f})")
        print(f"    max   {d.mfe_pips.max():>7.1f} pips")
        print(f"    trades reaching +2 pips: {100*(d.mfe_pips>=2).mean():.1f}%")
        print(f"    trades reaching +8 pips: {100*(d.mfe_pips>=8).mean():.1f}%")
        print(f"    trades reaching +20 pips:{100*(d.mfe_pips>=20).mean():>6.1f}%")


if __name__ == "__main__":
    main()
