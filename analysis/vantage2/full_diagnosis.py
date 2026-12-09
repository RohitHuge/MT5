"""Full diagnosis of the Vantage OCO strategy on the current losing streak.

Answers:
  1. exact mechanism of the loss
  2. which hour / day / direction / volatility regime is responsible
  3. what a filter would have to predict to break even
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "analysis" / "vantage2" / "oco_trades_v3.csv"

PIP = 0.10
USD_PER_PIP = 0.50        # 100 oz x 0.05 lots


def load() -> pd.DataFrame:
    d = pd.read_csv(CSV).drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["closed_at"] = pd.to_datetime(d["closed_at"], format="%Y.%m.%d %H:%M:%S")
    d["hold_s"] = (d.closed_at - d.opened_at).dt.total_seconds()
    d["hour"] = d.opened_at.dt.hour
    d["date"] = d.opened_at.dt.date
    d["mfe"] = (d.peak - d.entry).abs() / PIP
    # how far the stop sat from entry at exit, signed by direction
    # positive = stop was in profit, negative = stop was still a loss
    d["sl_from_entry"] = ((d.final_sl - d.entry) / PIP) * d.direction.map(
        {"BUY": 1, "SELL": -1})
    return d


def edge_table(d: pd.DataFrame, by: str, label: str) -> pd.DataFrame:
    g = d.groupby(by)
    out = pd.DataFrame({
        "n": g.size(),
        "net": g.profit.sum(),
        "wins": g.profit.apply(lambda s: (s > 0).sum()),
        "gw": g.profit.apply(lambda s: s[s > 0].sum()),
        "gl": g.profit.apply(lambda s: abs(s[s <= 0].sum())),
        "avg_w": g.apply(lambda x: x[x.profit > 0].profit.mean(), include_groups=False),
        "avg_l": g.apply(lambda x: x[x.profit <= 0].profit.mean(), include_groups=False),
        "mfe_med": g.mfe.median(),
        "mfe_p90": g.mfe.quantile(.90),
    })
    out["win_pct"] = 100 * out.wins / out.n
    out["pf"] = out.gw / out.gl.replace(0, np.nan)
    out["payoff"] = out.avg_w / out.avg_l.abs()
    out["need_pct"] = 100 / (1 + out.payoff)
    out["gap_pp"] = out.win_pct - out.need_pct
    return out


def main() -> None:
    d = load()
    clean = d[d.date.astype(str) != "2026-12-04"]     # 12-04 was migration chaos

    print("=" * 108)
    print("0. WHAT WE ARE LOOKING AT")
    print("=" * 108)
    print(f"  file        {CSV.name}")
    print(f"  period      {d.opened_at.min()} .. {d.opened_at.max()}")
    print(f"  all trades  {len(d)}   net {d.profit.sum():+.2f}")
    print(f"  clean only  {len(clean)}  net {clean.profit.sum():+.2f}  "
          f"(12-04 excluded: 31% win rate, migration day)")
    print()
    print("  per day:")
    for dt, g in d.groupby("date"):
        tag = "  <-- EXCLUDED" if str(dt) == "2026-12-04" else ""
        print(f"    {dt}  n={len(g):>5}  net={g.profit.sum():>+9.2f}  "
              f"win={100*(g.profit>0).mean():>5.1f}%  "
              f"PF={g[g.profit>0].profit.sum()/max(1e-9,abs(g[g.profit<=0].profit.sum())):>5.2f}{tag}")

    print()
    print("=" * 108)
    print("1. THE EXACT MECHANISM")
    print("=" * 108)
    w, l = clean[clean.profit > 0], clean[clean.profit <= 0]
    print(f"  winners          {len(w):>5}  avg {w.profit.mean():>+6.2f}  "
          f"total {w.profit.sum():>+9.2f}")
    print(f"  losers           {len(l):>5}  avg {l.profit.mean():>+6.2f}  "
          f"total {l.profit.sum():>+9.2f}")
    print(f"  payoff           {w.profit.mean()/abs(l.profit.mean()):>6.2f}:1")
    need = 100 / (1 + w.profit.mean() / abs(l.profit.mean()))
    print(f"  win rate needed  {need:>6.1f}%")
    print(f"  win rate actual  {100*len(w)/len(clean):>6.1f}%")
    print(f"  -> short by      {need - 100*len(w)/len(clean):>6.1f} percentage points")

    print()
    print("  loss shape (clean days):")
    b = pd.cut(clean.profit, [-100, -5, -2, 0, 2, 5, 100],
               labels=["<-5", "-5..-2", "-2..0", "0..2", "2..5", ">5"])
    vc = clean.groupby(b, observed=False).profit.agg(["count", "sum"])
    for idx, row in vc.iterrows():
        n = int(row["count"])
        if not n:
            continue
        print(f"    {str(idx):<9} n={n:>5}  {100*n/len(clean):>5.1f}%   "
              f"${row['sum']:>9.2f}")

    print()
    print("  HOW MANY TRADES ENDED WITH THE STOP STILL SHORT OF BREAKEVEN?")
    short = clean[(clean.profit < 0) & (clean.sl_from_entry < -0.4)]
    print(f"    n = {len(short)}   cost = {short.profit.sum():+.2f}")
    print(f"    of those, MFE >= 2 pips (trail did engage): "
          f"{(short.mfe >= 2).sum()}")
    print(f"    => breakeven lock would have recovered ~{-short.profit.sum():.2f}")

    print()
    print("=" * 108)
    print("2. BY HOUR (clean days)")
    print("=" * 108)
    h = edge_table(clean, "hour", "hour").sort_values("net")
    print(f"{'hour':<7}{'n':>6}{'net $':>10}{'win%':>7}{'need%':>7}{'gap':>7}"
          f"{'PF':>7}{'payoff':>8}{'MFEmed':>8}")
    for hr, r in h.iterrows():
        flag = "  CUT" if r.gap_pp < -1 else ("" if r.gap_pp < 1 else "  GOOD")
        print(f"{hr:02d}:00  {int(r.n):>6}{r.net:>10.2f}{r.win_pct:>7.1f}"
              f"{r.need_pct:>7.1f}{r.gap_pp:>+7.1f}{r.pf:>7.2f}"
              f"{r.payoff:>8.2f}{r.mfe_med:>8.1f}{flag}")

    print()
    print("=" * 108)
    print("3. BY DIRECTION")
    print("=" * 108)
    for side in ("BUY", "SELL"):
        s = clean[clean.direction == side]
        sw, sl = s[s.profit > 0], s[s.profit <= 0]
        pay = sw.profit.mean() / abs(sl.profit.mean())
        need_s = 100 / (1 + pay)
        print(f"  {side:<5} n={len(s):>5}  net={s.profit.sum():>+9.2f}  "
              f"win={100*len(sw)/len(s):>5.1f}%  need={need_s:>5.1f}%  "
              f"gap={100*len(sw)/len(s)-need_s:>+5.1f}pp  "
              f"avgW={sw.profit.mean():>+5.2f}  avgL={sl.profit.mean():>+6.2f}  "
              f"MFEmed={s.mfe.median():>4.1f}")

    print()
    print("=" * 108)
    print("4. BY VOLATILITY REGIME  (does MFE predict the outcome?)")
    print("=" * 108)
    # bucket by the hour's realised MFE as a proxy for 'how much the market moved'
    clean = clean.copy()
    hourly_mfe = clean.groupby(["date", "hour"]).mfe.median().rename("hr_mfe")
    clean = clean.join(hourly_mfe, on=["date", "hour"])
    clean["regime"] = pd.qcut(clean.hr_mfe, 4,
                              labels=["Q1 dead", "Q2 quiet", "Q3 lively", "Q4 moving"],
                              duplicates="drop")
    r = edge_table(clean, "regime", "regime")
    print(f"{'regime':<12}{'n':>7}{'net $':>10}{'win%':>7}{'need%':>7}{'gap':>7}"
          f"{'PF':>7}{'MFEmed':>8}")
    for rg, row in r.iterrows():
        print(f"{str(rg):<12}{int(row.n):>7}{row.net:>10.2f}{row.win_pct:>7.1f}"
              f"{row.need_pct:>7.1f}{row.gap_pp:>+7.1f}{row.pf:>7.2f}"
              f"{row.mfe_med:>8.1f}")

    print()
    print("=" * 108)
    print("5. BY DAY OF WEEK / SESSION BLOCK")
    print("=" * 108)
    clean["dow"] = clean.opened_at.dt.day_name()
    for col in ("dow",):
        t = edge_table(clean, col, col)
        print(f"{col:<12}{'n':>7}{'net $':>10}{'win%':>7}{'gap':>7}{'PF':>7}")
        for k, row in t.iterrows():
            print(f"{str(k):<12}{int(row.n):>7}{row.net:>10.2f}"
                  f"{row.win_pct:>7.1f}{row.gap_pp:>+7.1f}{row.pf:>7.2f}")

    print()
    blocks = {"00-02": range(0, 3), "03-06": range(3, 7), "07-09": range(7, 10),
              "10-13": range(10, 14), "14-17": range(14, 18),
              "18-21": range(18, 22), "22-23": range(22, 24)}
    print(f"{'block':<8}{'n':>7}{'net $':>10}{'win%':>7}{'need%':>7}{'gap':>7}{'PF':>7}")
    for name, hrs in blocks.items():
        s = clean[clean.hour.isin(list(hrs))]
        if not len(s):
            continue
        sw, sl = s[s.profit > 0], s[s.profit <= 0]
        pay = sw.profit.mean() / abs(sl.profit.mean())
        nd = 100 / (1 + pay)
        pf = sw.profit.sum() / max(1e-9, abs(sl.profit.sum()))
        print(f"{name:<8}{len(s):>7}{s.profit.sum():>10.2f}"
              f"{100*len(sw)/len(s):>7.1f}{nd:>7.1f}"
              f"{100*len(sw)/len(s)-nd:>+7.1f}{pf:>7.2f}")

    print()
    print("=" * 108)
    print("6. WHAT A FILTER WOULD HAVE TO DO")
    print("=" * 108)
    total = clean.profit.sum()
    print(f"  current net (clean days)        {total:>+9.2f}")
    for name, hrs in (("07-09", [7, 8, 9]), ("07-09 + 18-21", [7, 8, 9, 18, 19, 20, 21])):
        drop = clean[clean.hour.isin(hrs)]
        print(f"  drop {name:<16} ({len(drop):>4} trades) "
              f"-> {total - drop.profit.sum():>+9.2f}")
    se = clean[clean.direction == "SELL"]
    print(f"  drop SELL entirely ({len(se):>4} trades)      "
          f"-> {total - se.profit.sum():>+9.2f}")
    se_bad = clean[(clean.direction == "SELL") & (clean.hour.isin([7, 8, 9]))]
    print(f"  drop SELL in 07-09 ({len(se_bad):>3} trades)      "
          f"-> {total - se_bad.profit.sum():>+9.2f}")
    short = clean[(clean.profit < 0) & (clean.sl_from_entry < -0.4)]
    print(f"  breakeven lock on all losers      "
          f"-> {total - short.profit.sum():>+9.2f}")


if __name__ == "__main__":
    main()
