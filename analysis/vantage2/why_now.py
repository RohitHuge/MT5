"""Dec 3 (profitable) vs Dec 7-8 (losing) — same code, same config.

What actually differs? Compare win rate, payoff, MFE, direction, session.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def load(p: Path) -> pd.DataFrame:
    d = pd.read_csv(p).drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["closed_at"] = pd.to_datetime(d["closed_at"], format="%Y.%m.%d %H:%M:%S")
    d["hold_s"] = (d.closed_at - d.opened_at).dt.total_seconds()
    d["hour"] = d.opened_at.dt.hour
    d["date"] = d.opened_at.dt.date
    d["mfe"] = (d.peak - d.entry).abs() / 0.10
    d["mae_proxy"] = np.nan
    return d


old = load(ROOT / "analysis" / "vantage" / "oco_trades.csv")     # profitable era
new = load(ROOT / "analysis" / "vantage2" / "oco_trades.csv")    # losing era

# split the new file into its days
d04 = new[new.date.astype(str) == "2026-12-04"]
d07 = new[new.date.astype(str) == "2026-12-07"]
d08 = new[new.date.astype(str) == "2026-12-08"]
old_clean = old[old.date.astype(str).isin(["2026-12-01", "2026-12-02", "2026-12-03"])]


def summarise(d: pd.DataFrame) -> dict:
    w = d[d.profit > 0]
    l = d[d.profit <= 0]
    payoff = w.profit.mean() / abs(l.profit.mean()) if len(l) and len(w) else np.nan
    need = 100 / (1 + payoff) if payoff and payoff > 0 else np.nan
    return {
        "n": len(d),
        "net": d.profit.sum(),
        "avg": d.profit.mean(),
        "win%": 100 * len(w) / len(d) if len(d) else np.nan,
        "avg_w": w.profit.mean() if len(w) else np.nan,
        "avg_l": l.profit.mean() if len(l) else np.nan,
        "payoff": payoff,
        "need%": need,
        "gap": (100 * len(w) / len(d) - need) if len(d) and need == need else np.nan,
        "pf": w.profit.sum() / abs(l.profit.sum()) if len(l) and l.profit.sum() else np.nan,
        "med_mfe": d.mfe.median(),
        "p90_mfe": d.mfe.quantile(.90),
        "ge2": 100 * (d.mfe >= 2).mean(),
        "ge5": 100 * (d.mfe >= 5).mean(),
        "med_hold": d.hold_s.median(),
        "full_stop%": 100 * (d.profit <= -4.99).mean(),
    }


rows = [
    ("Dec 1-3 (profit)", summarise(old_clean)),
    ("Dec 04 (anomaly)", summarise(d04)),
    ("Dec 07", summarise(d07)),
    ("Dec 08", summarise(d08)),
]

print("=" * 110)
print("SAME CODE, SAME CONFIG — WHAT DIFFERS")
print("=" * 110)
keys = [
    ("trades", "n", "{:>16.0f}"),
    ("net $", "net", "{:>16.2f}"),
    ("avg/trade $", "avg", "{:>16.2f}"),
    ("win %", "win%", "{:>16.1f}"),
    ("avg win $", "avg_w", "{:>16.2f}"),
    ("avg loss $", "avg_l", "{:>16.2f}"),
    ("payoff", "payoff", "{:>16.2f}"),
    ("win% needed", "need%", "{:>16.1f}"),
    ("gap (pp)", "gap", "{:>16.1f}"),
    ("profit factor", "pf", "{:>16.2f}"),
    ("median MFE", "med_mfe", "{:>16.1f}"),
    ("p90 MFE", "p90_mfe", "{:>16.1f}"),
    ("% reach +2p", "ge2", "{:>16.1f}"),
    ("% reach +5p", "ge5", "{:>16.1f}"),
    ("median hold s", "med_hold", "{:>16.0f}"),
    ("full stops %", "full_stop%", "{:>16.1f}"),
]
print(f"{'metric':<18}", end="")
for label, _ in rows:
    print(f"{label:>16}", end="")
print()
print("-" * 110)
for label, key, fmt in keys:
    print(f"{label:<18}", end="")
    for _, s in rows:
        v = s[key]
        print(fmt.format(0 if v != v else v), end="")
    print()

print()
print("=" * 110)
print("DIRECTION BY DAY")
print("=" * 110)
print(f"{'day':<12}{'BUY n':>7}{'BUY net':>10}{'BUY win%':>10}"
      f"{'SELL n':>8}{'SELL net':>10}{'SELL win%':>11}")
for label, d in (("Dec1-3", old_clean), ("Dec04", d04), ("Dec07", d07), ("Dec08", d08)):
    for side in ("BUY", "SELL"):
        pass
    b = d[d.direction == "BUY"]
    s = d[d.direction == "SELL"]
    print(f"{label:<12}{len(b):>7}{b.profit.sum():>10.2f}"
          f"{100*(b.profit>0).mean() if len(b) else 0:>10.1f}"
          f"{len(s):>8}{s.profit.sum():>10.2f}"
          f"{100*(s.profit>0).mean() if len(s) else 0:>11.1f}")

print()
print("=" * 110)
print("THE DEC 4 ANOMALY — 31.5% win rate, worst loss -20.94")
print("=" * 110)
print(f"  trades          {len(d04)}")
print(f"  win%            {100*(d04.profit>0).mean():.1f}")
print(f"  worst loss      {d04.profit.min():.2f}")
print(f"  losses < -5     {(d04.profit < -5).sum()}   (a 10-pip stop should never exceed -5.00)")
print(f"  lots used       {sorted(d04.lots.unique())}")
print()
print("  Losses worse than the configured stop mean the SL was NOT enforced:")
print(f"    total loss from them: {d04[d04.profit < -5].profit.sum():.2f}")
print()
print("  sample of the bad ones:")
for _, r in d04[d04.profit < -5].head(8).iterrows():
    print(f"    {r.opened_at}  {r.direction:<5} entry {r.entry:.2f} "
          f"sl {r.initial_sl:.2f} exit {r.exit_price:.2f}  loss {r.profit:.2f}")

print()
print("=" * 110)
print("SESSION SHIFT — where the trades happened")
print("=" * 110)
print(f"{'block':<16}{'Dec1-3 n':>10}{'net':>10}{'Dec7-8 n':>10}{'net':>10}")
blocks = {
    "00-02 Asia": range(0, 3),
    "03-06 ": range(3, 7),
    "07-09 ": range(7, 10),
    "10-13 ": range(10, 14),
    "14-17 ": range(14, 18),
    "18-21 ": range(18, 22),
    "22-23 ": range(22, 24),
}
d78 = pd.concat([d07, d08])
for name, hrs in blocks.items():
    a = old_clean[old_clean.hour.isin(list(hrs))]
    b = d78[d78.hour.isin(list(hrs))]
    print(f"{name:<16}{len(a):>10}{a.profit.sum():>10.2f}"
          f"{len(b):>10}{b.profit.sum():>10.2f}")
