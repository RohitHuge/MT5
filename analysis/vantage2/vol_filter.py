"""Correct the breakeven-lock valuation and build a CAUSAL volatility filter.

Two corrections to the earlier output:
  1. The lock only helps a loser if the trail actually engaged. Count those only.
  2. The 'regime' table used the same hour's outcome (look-ahead). Replace it
     with a causal proxy an EA could compute live: the price range of the last
     60 minutes, measured from entry prices already seen.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "analysis" / "vantage2" / "oco_trades_v3.csv"
PIP = 0.10
ACTIVATION = 2.0     # trail_activation_pips in the live config


def load() -> pd.DataFrame:
    d = pd.read_csv(CSV).drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["hour"] = d.opened_at.dt.hour
    d["date"] = d.opened_at.dt.date
    d["mfe"] = (d.peak - d.entry).abs() / PIP
    d = d[d.date.astype(str) != "2026-12-04"]
    return d.sort_values("opened_at").reset_index(drop=True)


def causal_range_60m(d: pd.DataFrame) -> pd.Series:
    """For each trade, the high-low range of ENTRY PRICES seen in the previous
    60 minutes. Entries are real fills, so an EA observes them in real time.
    This is a stand-in for 'how much is the market moving'."""
    t = d.opened_at.values
    p = d.entry.values
    out = np.full(len(d), np.nan)
    lo = 0
    for i in range(len(d)):
        window_start = t[i] - np.timedelta64(60, "m")
        while lo < i and t[lo] < window_start:
            lo += 1
        if i - lo >= 5:
            w = p[lo:i]
            out[i] = (w.max() - w.min()) / PIP
    return pd.Series(out, index=d.index)


def main() -> None:
    d = load()
    print("=" * 100)
    print("CORRECTED: WHAT THE BREAKEVEN LOCK IS ACTUALLY WORTH")
    print("=" * 100)
    losers = d[d.profit < 0]
    engaged = losers[losers.mfe >= ACTIVATION]
    never = losers[losers.mfe < ACTIVATION]
    print(f"  total losers                        {len(losers):>5}  "
          f"cost {losers.profit.sum():>+10.2f}")
    print(f"  losers that NEVER reached +{ACTIVATION:.0f} pips   {len(never):>5}  "
          f"cost {never.profit.sum():>+10.2f}   ({100*len(never)/len(losers):.0f}%)")
    print(f"  losers that DID reach +{ACTIVATION:.0f} pips       {len(engaged):>5}  "
          f"cost {engaged.profit.sum():>+10.2f}")
    print()
    print("  The lock can only convert the second group. A trade that goes")
    print("  straight to the stop never activates the trail, so nothing to lock.")
    print(f"  => realistic lock benefit ~= {-engaged.profit.sum():.2f} "
          f"(turning those {len(engaged)} into ~breakeven)")
    print(f"  => net would go from {d.profit.sum():+.2f} to "
          f"{d.profit.sum() - engaged.profit.sum():+.2f}")

    # --- causal volatility filter -------------------------------------
    d["rng60"] = causal_range_60m(d)
    usable = d.dropna(subset=["rng60"]).copy()
    usable["vol_q"] = pd.qcut(usable.rng60, 5,
                              labels=["V1 dead", "V2 low", "V3 mid",
                                      "V4 high", "V5 very high"],
                              duplicates="drop")

    print()
    print("=" * 100)
    print("CAUSAL VOLATILITY FILTER — 60-minute range of recent entries")
    print("=" * 100)
    print("  (computable live: no look-ahead, uses only fills already printed)")
    print()
    print(f"{'bucket':<14}{'rng60 pips':>12}{'n':>7}{'net $':>10}{'win%':>7}"
          f"{'need%':>7}{'gap':>7}{'PF':>7}")
    for q, g in usable.groupby("vol_q", observed=True):
        w, l = g[g.profit > 0], g[g.profit <= 0]
        pay = w.profit.mean() / abs(l.profit.mean())
        need = 100 / (1 + pay)
        pf = w.profit.sum() / max(1e-9, abs(l.profit.sum()))
        rng = f"{g.rng60.min():.0f}-{g.rng60.max():.0f}"
        print(f"{str(q):<14}{rng:>12}{len(g):>7}{g.profit.sum():>10.2f}"
              f"{100*len(w)/len(g):>7.1f}{need:>7.1f}"
              f"{100*len(w)/len(g)-need:>+7.1f}{pf:>7.2f}")

    print()
    print("  what-if: skip trades below a range threshold")
    print(f"  {'threshold':<14}{'trades kept':>13}{'net $':>10}{'vs now':>10}")
    base = usable.profit.sum()
    for thr in (10, 15, 20, 25, 30, 40):
        keep = usable[usable.rng60 >= thr]
        if len(keep) < 50:
            continue
        print(f"  rng60 >= {thr:<4}{len(keep):>13}{keep.profit.sum():>10.2f}"
              f"{keep.profit.sum()-base:>+10.2f}")

    print()
    print("=" * 100)
    print("COMBINED: hour filter + volatility filter")
    print("=" * 100)
    combos = [
        ("baseline (everything)", lambda x: x),
        ("drop hours 07-09", lambda x: x[~x.hour.isin([7, 8, 9])]),
        ("drop hours 07-09,18-21", lambda x: x[~x.hour.isin([7, 8, 9, 18, 19, 20, 21])]),
        ("rng60>=20", lambda x: x[x.rng60 >= 20]),
        ("rng60>=20 AND drop 07-09", lambda x: x[(x.rng60 >= 20) & (~x.hour.isin([7, 8, 9]))]),
        ("rng60>=20, no SELL in 07-09",
         lambda x: x[(x.rng60 >= 20) & ~((x.direction == "SELL") & (x.hour.isin([7, 8, 9])))]),
    ]
    print(f"{'config':<32}{'trades':>8}{'net $':>10}{'delta':>10}")
    for name, fn in combos:
        s = fn(usable)
        if not len(s):
            continue
        print(f"{name:<32}{len(s):>8}{s.profit.sum():>10.2f}"
              f"{s.profit.sum()-base:>+10.2f}")

    print()
    print("=" * 100)
    print("SELL SIDE — is it always bad or just in specific conditions?")
    print("=" * 100)
    for q, g in usable.groupby("vol_q", observed=True):
        b = g[g.direction == "BUY"]
        s = g[g.direction == "SELL"]
        def pf(x):
            w, l = x[x.profit > 0], x[x.profit <= 0]
            return w.profit.sum() / max(1e-9, abs(l.profit.sum()))
        print(f"  {str(q):<14} BUY n={len(b):>4} net={b.profit.sum():>+8.2f} "
              f"PF={pf(b):>5.2f}   SELL n={len(s):>4} net={s.profit.sum():>+8.2f} "
              f"PF={pf(s):>5.2f}")


if __name__ == "__main__":
    main()
