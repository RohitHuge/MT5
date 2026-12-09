"""Why is the Vantage bot losing ~$50/day now?

Compares the profitable early window against the current losing days,
by hour, by day, and by direction. Also checks whether the losing hours
are the ones the earlier analysis recommended cutting.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "analysis" / "vantage2" / "oco_trades.csv"


def load() -> pd.DataFrame:
    d = pd.read_csv(CSV).drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["closed_at"] = pd.to_datetime(d["closed_at"], format="%Y.%m.%d %H:%M:%S")
    d["hold_s"] = (d.closed_at - d.opened_at).dt.total_seconds()
    d["hour"] = d.opened_at.dt.hour
    d["date"] = d.opened_at.dt.date
    d["mfe_pips"] = (d.peak - d.entry).abs() / 0.10
    return d


def net_by_day(d: pd.DataFrame) -> pd.DataFrame:
    g = d.groupby("date")
    out = pd.DataFrame({
        "n": g.size(),
        "net": g.profit.sum(),
        "wins": g.profit.apply(lambda s: (s > 0).sum()),
        "gw": g.profit.apply(lambda s: s[s > 0].sum()),
        "gl": g.profit.apply(lambda s: abs(s[s <= 0].sum())),
        "full_stops": g.profit.apply(lambda s: (s <= -4.99).sum()),
        "med_mfe": g.mfe_pips.median(),
        "med_hold": g.hold_s.median(),
    })
    out["win_pct"] = 100 * out.wins / out.n
    out["pf"] = out.gw / out.gl.replace(0, np.nan)
    out["avg"] = out.net / out.n
    return out


def main() -> None:
    d = load()
    print("=" * 100)
    print("VANTAGE BOT — FULL HISTORY")
    print("=" * 100)
    print(f"  trades   {len(d)}")
    print(f"  period   {d.opened_at.min()} .. {d.opened_at.max()}")
    print(f"  net      {d.profit.sum():+.2f}")
    print(f"  win%     {100*(d.profit>0).mean():.1f}")
    print(f"  PF       {d[d.profit>0].profit.sum()/abs(d[d.profit<=0].profit.sum()):.2f}")

    daily = net_by_day(d)
    print()
    print("=" * 100)
    print("BY DAY")
    print("=" * 100)
    print(f"{'date':<12}{'trades':>7}{'net $':>10}{'avg $':>8}{'win%':>7}{'PF':>7}"
          f"{'full stops':>11}{'med MFE':>9}{'med hold':>9}")
    for dt, r in daily.iterrows():
        print(f"{str(dt):<12}{int(r.n):>7}{r.net:>10.2f}{r.avg:>8.2f}"
              f"{r.win_pct:>7.1f}{r.pf:>7.2f}{int(r.full_stops):>11}"
              f"{r.med_mfe:>9.1f}{r.med_hold:>9.0f}")

    # split into the profitable early run vs the recent losing stretch
    print()
    print("=" * 100)
    print("EARLY (<= 12-03)  vs  RECENT (>= 12-04)")
    print("=" * 100)
    early = d[d.opened_at < "2026-12-04"]
    recent = d[d.opened_at >= "2026-12-04"]
    for label, s in (("early", early), ("recent", recent)):
        if not len(s):
            continue
        pf = s[s.profit > 0].profit.sum() / abs(s[s.profit <= 0].profit.sum())
        print(f"  {label:<7} n={len(s):>5}  net={s.profit.sum():>+9.2f}  "
              f"avg={s.profit.mean():>+7.2f}  win%={100*(s.profit>0).mean():>5.1f}  "
              f"PF={pf:>5.2f}  medMFE={s.mfe_pips.median():>5.1f}  "
              f"medHold={s.hold_s.median():>5.0f}s")

    if not len(recent):
        print("  no trades after 12-03 in this file")
        return

    print()
    print("=" * 100)
    print("RECENT (12-04 onward) BY HOUR  — where is the $50/day going?")
    print("=" * 100)
    g = recent.groupby("hour")
    h = pd.DataFrame({
        "n": g.size(), "net": g.profit.sum(),
        "wins": g.profit.apply(lambda s: (s > 0).sum()),
        "gw": g.profit.apply(lambda s: s[s > 0].sum()),
        "gl": g.profit.apply(lambda s: abs(s[s <= 0].sum())),
        "stops": g.profit.apply(lambda s: (s <= -4.99).sum()),
        "mfe": g.mfe_pips.median(),
    })
    h["win_pct"] = 100 * h.wins / h.n
    h["pf"] = h.gw / h.gl.replace(0, np.nan)
    h = h.sort_values("net")
    print(f"{'hour':<7}{'trades':>7}{'net $':>10}{'win%':>7}{'PF':>7}"
          f"{'full stops':>11}{'med MFE':>9}")
    for hr, r in h.iterrows():
        print(f"{hr:02d}:00  {int(r.n):>7}{r.net:>10.2f}{r.win_pct:>7.1f}"
              f"{r.pf:>7.2f}{int(r.stops):>11}{r.mfe:>9.1f}")

    print(f"\n  negative hours: {(h.net<0).sum()}  total {h[h.net<0].net.sum():+.2f}")
    print(f"  positive hours: {(h.net>0).sum()}  total {h[h.net>0].net.sum():+.2f}")

    # was the 07/10 cut respected?
    print()
    print("=" * 100)
    print("DID THE 07:00 / 10:00 CUT GET APPLIED?")
    print("=" * 100)
    for label, s in (("early", early), ("recent", recent)):
        sub = s[s.hour.isin([7, 10])]
        print(f"  {label:<7} trades in 07/10 = {len(sub):>5}  net = {sub.profit.sum():>+9.2f}")

    print()
    print("=" * 100)
    print("BY DIRECTION")
    print("=" * 100)
    for label, s in (("early", early), ("recent", recent)):
        print(f"  {label}")
        for side in ("BUY", "SELL"):
            q = s[s.direction == side]
            if not len(q):
                continue
            pf = q[q.profit > 0].profit.sum() / abs(q[q.profit <= 0].profit.sum() or 1)
            print(f"    {side:<5} n={len(q):>5}  net={q.profit.sum():>+9.2f}  "
                  f"win%={100*(q.profit>0).mean():>5.1f}  PF={pf:>5.2f}")

    print()
    print("=" * 100)
    print("LOSS SHAPE — recent")
    print("=" * 100)
    los = recent[recent.profit < 0]
    win = recent[recent.profit > 0]
    print(f"  losers            {len(los)}  ({100*len(los)/len(recent):.1f}%)")
    print(f"  at the full stop  {(los.profit <= -4.99).sum()}"
          f"  = {100*(los.profit <= -4.99).mean():.0f}% of losers")
    print(f"  avg loss          {los.profit.mean():.2f}")
    print(f"  avg win           {win.profit.mean():.2f}")
    print(f"  payoff            {abs(win.profit.mean()/los.profit.mean()):.2f}:1")
    need = 100 / (1 + abs(win.profit.mean() / los.profit.mean()))
    print(f"  win rate needed   {need:.1f}%")
    print(f"  win rate actual   {100*len(win)/len(recent):.1f}%")
    print(f"  gap               {100*len(win)/len(recent) - need:+.1f} points")

    print()
    print("  P&L buckets")
    b = pd.cut(recent.profit, [-1000, -5, -2, 0, 2, 5, 1000],
               labels=["<-5", "-5..-2", "-2..0", "0..2", "2..5", ">5"])
    vc = recent.groupby(b, observed=False).profit.agg(["count", "sum"])
    for idx, row in vc.iterrows():
        n = int(row["count"])
        if not n:
            continue
        print(f"    {str(idx):<9} n={n:>5}  {100*n/len(recent):>5.1f}%  ${row['sum']:>9.2f}")

    print()
    print("=" * 100)
    print("MFE COMPARISON — has the market changed?")
    print("=" * 100)
    for label, s in (("early", early), ("recent", recent)):
        q = s.mfe_pips.quantile([.5, .75, .9])
        print(f"  {label:<7} median={q[.5]:>5.1f}  p75={q[.75]:>5.1f}  p90={q[.9]:>5.1f}"
              f"   reaching +2 pips: {100*(s.mfe_pips>=2).mean():>5.1f}%"
              f"   +5 pips: {100*(s.mfe_pips>=5).mean():>5.1f}%")


if __name__ == "__main__":
    main()
