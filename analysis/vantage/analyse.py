"""Vantage demo account — hourly / daily profitability analysis.

Reads analysis/vantage/oco_trades.csv (the archived live trade log).
Timestamps are BROKER time (UTC+2 on this account).

Units on this account:
  pip_points = 10, _Point = 0.01  ->  1 pip = $0.10 of gold price
  lots 0.05, contract 100 oz       ->  1 pip = $0.50 of money
  initial_sl 10 pips               ->  $5.00 risk per trade
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "analysis" / "vantage" / "oco_trades.csv"

USD_PER_PIP = 0.50          # 100 oz x 0.01 point x 10 pip_points / ... verified below
PIP = 0.10                  # $0.10 of price


def load() -> pd.DataFrame:
    d = pd.read_csv(CSV)
    d = d.drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["closed_at"] = pd.to_datetime(d["closed_at"], format="%Y.%m.%d %H:%M:%S")
    d["hold_s"] = (d["closed_at"] - d["opened_at"]).dt.total_seconds()
    d["hour"] = d["opened_at"].dt.hour
    d["date"] = d["opened_at"].dt.date
    d["mfe_pips"] = (d.peak - d.entry).abs() / PIP
    d["risk_usd"] = (d.initial_sl - d.entry).abs() * 100 * d.lots
    return d


def hourly(d: pd.DataFrame) -> pd.DataFrame:
    g = d.groupby("hour")
    out = pd.DataFrame({
        "n": g.size(),
        "net": g.profit.sum(),
        "wins": g.profit.apply(lambda s: (s > 0).sum()),
        "gross_w": g.profit.apply(lambda s: s[s > 0].sum()),
        "gross_l": g.profit.apply(lambda s: abs(s[s <= 0].sum())),
        "avg": g.profit.mean(),
        "worst": g.profit.min(),
        "median_mfe": g.mfe_pips.median(),
    })
    out["win_pct"] = 100 * out.wins / out.n
    out["pf"] = out.gross_w / out.gross_l.replace(0, np.nan)
    out["share_of_net"] = 100 * out.net / d.profit.sum()
    return out.sort_values("net")


def block(df: pd.DataFrame, title: str, col: str = "hour") -> None:
    print("\n" + "=" * 104)
    print(title)
    print("=" * 104)
    print(f"{col:<7}{'trades':>7}{'net $':>10}{'share':>8}{'win%':>7}"
          f"{'avg $':>8}{'PF':>7}{'gross win':>11}{'gross loss':>11}{'med MFE':>9}")
    for idx, r in df.iterrows():
        print(f"{str(idx):<7}{int(r.n):>7}{r.net:>10.2f}{r.share_of_net:>7.1f}%"
              f"{r.win_pct:>7.1f}{r.avg:>8.2f}{r.pf:>7.2f}"
              f"{r.gross_w:>11.2f}{-r.gross_l:>11.2f}{r.median_mfe:>9.1f}")


def main() -> None:
    d = load()
    total = d.profit.sum()

    print("=" * 104)
    print("VANTAGE DEMO — TRADE LOG ANALYSIS")
    print("=" * 104)
    print(f"  file           {CSV.name}")
    print(f"  trades         {len(d)}  (after de-duplicating ticket+closed_at)")
    print(f"  period         {d.opened_at.min()} .. {d.opened_at.max()}  (broker time)")
    print(f"  trading days   {d.date.nunique()}")
    print(f"  net            {total:+.2f} USD")
    print(f"  win rate       {100*(d.profit>0).mean():.1f}%")
    print(f"  avg win        {d[d.profit>0].profit.mean():+.2f}")
    print(f"  avg loss       {d[d.profit<=0].profit.mean():+.2f}")
    print(f"  profit factor  {d[d.profit>0].profit.sum() / abs(d[d.profit<=0].profit.sum()):.2f}")
    print(f"  median hold    {d.hold_s.median():.0f}s   "
          f"({100*(d.hold_s<10).mean():.0f}% closed in under 10s)")

    h = hourly(d)
    block(h, "BY HOUR (broker time = UTC+2) — worst to best")

    print("\n" + "=" * 104)
    print("ANSWER TO THE QUESTION")
    print("=" * 104)

    neg = h[h.net < 0]
    pos = h[h.net > 0]
    pos = pos.sort_values("net")

    print(f"\n  OVERALL NEGATIVE hours ({len(neg)} of 24) — these eat the profit")
    print(f"  {'hour':<7}{'net $':>10}{'trades':>8}{'win%':>7}{'PF':>7}   verdict")
    for hr, r in neg.iterrows():
        print(f"  {hr:02d}:00  {r.net:>10.2f}{int(r.n):>8}{r.win_pct:>7.1f}{r.pf:>7.2f}"
              f"   {'CUT' if r.net < -50 else 'weak'}")
    print(f"  {'TOTAL':<7}{neg.net.sum():>10.2f}{int(neg.n.sum()):>8}")

    print(f"\n  BARELY POSITIVE hours — thin margin, fragile")
    thin = pos[pos.net < 50]
    for hr, r in thin.iterrows():
        print(f"  {hr:02d}:00  {r.net:>10.2f}{int(r.n):>8}{r.win_pct:>7.1f}{r.pf:>7.2f}"
              f"   {'marginal' if r.pf < 1.15 else 'ok-pf'}")

    print(f"\n  GENUINELY PROFITABLE hours (net >= $50)")
    for hr, r in pos[pos.net >= 50].iterrows():
        print(f"  {hr:02d}:00  {r.net:>10.2f}{int(r.n):>8}{r.win_pct:>7.1f}{r.pf:>7.2f}")

    kept = pos[pos.net >= 50].net.sum()
    print(f"\n  net if we ONLY traded the >= $50 hours : {kept:+.2f}")
    print(f"  net if we DROPPED the negative hours   : {total - neg.net.sum():+.2f}")
    print(f"  actual net                             : {total:+.2f}")
    print(f"  money lost to negative hours           : {neg.net.sum():+.2f}")

    # daily view
    g = d.groupby("date")
    daily = pd.DataFrame({
        "n": g.size(),
        "net": g.profit.sum(),
        "wins": g.profit.apply(lambda s: (s > 0).sum()),
        "gross_w": g.profit.apply(lambda s: s[s > 0].sum()),
        "gross_l": g.profit.apply(lambda s: abs(s[s <= 0].sum())),
        "avg": g.profit.mean(),
        "median_mfe": g.mfe_pips.median(),
    })
    daily["win_pct"] = 100 * daily.wins / daily.n
    daily["pf"] = daily.gross_w / daily.gross_l.replace(0, np.nan)
    daily["share_of_net"] = 100 * daily.net / total
    d2 = daily.reset_index().set_index("date")
    d2.index = [str(x) for x in d2.index]
    block(d2, "BY DAY (broker time)", "date")

    # hourly x direction — is one side systematically worse?
    print("\n" + "=" * 104)
    print("BY HOUR x DIRECTION — which side bleeds")
    print("=" * 104)
    print(f"{'hour':<7}{'BUY n':>7}{'BUY net':>10}{'SELL n':>8}{'SELL net':>10}"
          f"{'BUY win%':>10}{'SELL win%':>11}")
    for hr in sorted(d.hour.unique()):
        sub = d[d.hour == hr]
        b = sub[sub.direction == "BUY"]
        s = sub[sub.direction == "SELL"]
        print(f"{hr:02d}:00 {len(b):>7}{b.profit.sum():>10.2f}"
              f"{len(s):>8}{s.profit.sum():>10.2f}"
              f"{100*(b.profit>0).mean() if len(b) else 0:>10.1f}"
              f"{100*(s.profit>0).mean() if len(s) else 0:>11.1f}")

    print("\n" + "=" * 104)
    print("LOSS PROFILE — how the money is lost")
    print("=" * 104)
    losers = d[d.profit < 0]
    winners = d[d.profit > 0]
    print(f"  losers                 {len(losers)}  ({100*len(losers)/len(d):.1f}%)")
    print(f"  full stops (<= -5.00)  {(losers.profit <= -5).sum()}"
          f"  = {100*(losers.profit <= -5).mean():.0f}% of losers")
    print(f"  beyond the stop (< -5) {(losers.profit < -5).sum()}")
    print(f"  total lost             {losers.profit.sum():.2f}")
    print(f"  biggest win            {winners.profit.max():.2f}")
    print(f"  biggest loss           {losers.profit.min():.2f}")

    print("\n  P&L buckets")
    b = pd.cut(d.profit, [-1000, -5, -2, 0, 2, 5, 1000],
               labels=["<-5", "-5..-2", "-2..0", "0..2", "2..5", ">5"])
    vc = d.groupby(b, observed=False).profit.agg(["count", "sum"])
    for idx, row in vc.iterrows():
        n = int(row["count"])
        if n == 0:
            continue
        print(f"    {str(idx):<9} n={n:>5}  {100*n/len(d):>5.1f}%  "
              f"sum=${row['sum']:>9.2f}")

    print("\n" + "=" * 104)
    print("MFE — how far trades actually run (sets the realistic trail)")
    print("=" * 104)
    q = d.mfe_pips.quantile([.25, .5, .75, .9, .95, .99])
    for k, v in q.items():
        print(f"  p{int(k*100):<3} {v:>7.1f} pips  (${v*USD_PER_PIP:>6.2f})")
    print(f"  trades reaching +2 pips  {100*(d.mfe_pips>=2).mean():>5.1f}%")
    print(f"  trades reaching +5 pips  {100*(d.mfe_pips>=5).mean():>5.1f}%")
    print(f"  trades reaching +10 pips {100*(d.mfe_pips>=10).mean():>5.1f}%")


if __name__ == "__main__":
    main()
