"""Compare the same OCO strategy on Vantage vs XM using the trade CSVs.

Both files use the same schema:
ticket,direction,entry,initial_sl,final_sl,peak,exit_price,reason,lots,profit,
opened_at,closed_at,bars_held

Broker timestamps are UTC+2 in both cases.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def load(path: Path, label: str, since=None) -> pd.DataFrame:
    df = pd.read_csv(path)
    df = df.drop_duplicates(subset=["ticket", "closed_at"])
    df["opened_at"] = pd.to_datetime(df["opened_at"], format="%Y.%m.%d %H:%M:%S")
    df["closed_at"] = pd.to_datetime(df["closed_at"], format="%Y.%m.%d %H:%M:%S")
    df["hold_s"] = (df["closed_at"] - df["opened_at"]).dt.total_seconds()
    df["broker"] = label
    if since is not None:
        df = df[df["opened_at"] >= since]
    return df.reset_index(drop=True)


def stats(df: pd.DataFrame, label: str) -> dict:
    w = df[df.profit > 0]
    l = df[df.profit <= 0]
    gross_w = w.profit.sum()
    gross_l = abs(l.profit.sum())
    pf = gross_w / gross_l if gross_l else float("inf")

    # how far past the stop did losers exit?  (exit slippage)
    losers = df[df.profit < 0].copy()
    return {
        "label": label,
        "trades": len(df),
        "net": df.profit.sum(),
        "wins": len(w),
        "win_pct": 100.0 * len(w) / len(df) if len(df) else 0,
        "avg_win": w.profit.mean() if len(w) else 0,
        "avg_loss": l.profit.mean() if len(l) else 0,
        "gross_w": gross_w,
        "gross_l": gross_l,
        "pf": pf,
        "median_hold": df.hold_s.median(),
        "pct_under_10s": 100.0 * (df.hold_s < 10).mean(),
        "biggest_win": w.profit.max() if len(w) else 0,
        "biggest_loss": l.profit.min() if len(l) else 0,
        # full-stop losses: at or beyond the configured $-5 (0.05 lots, 10 pips)
        "full_stops": int((df.profit <= -5.0).sum()),
        "losses_beyond_5": int((df.profit < -5.0).sum()),
    }


def show(rows: list[dict]) -> None:
    print(f"\n{'metric':<22}", end="")
    for r in rows:
        print(f"{r['label']:>18}", end="")
    print()
    print("-" * (22 + 18 * len(rows)))
    order = [
        ("trades", "trades", "{:>18.0f}"),
        ("net $", "net", "{:>18.2f}"),
        ("win %", "win_pct", "{:>18.1f}"),
        ("avg win $", "avg_win", "{:>18.2f}"),
        ("avg loss $", "avg_loss", "{:>18.2f}"),
        ("gross win $", "gross_w", "{:>18.2f}"),
        ("gross loss $", "gross_l", "{:>18.2f}"),
        ("profit factor", "pf", "{:>18.2f}"),
        ("median hold s", "median_hold", "{:>18.1f}"),
        ("% under 10 s", "pct_under_10s", "{:>18.1f}"),
        ("biggest win $", "biggest_win", "{:>18.2f}"),
        ("biggest loss $", "biggest_loss", "{:>18.2f}"),
        ("full stops <=-$5", "full_stops", "{:>18.0f}"),
        ("losses beyond -$5", "losses_beyond_5", "{:>18.0f}"),
    ]
    for label, key, fmt in order:
        print(f"{label:<22}", end="")
        for r in rows:
            print(fmt.format(r[key]), end="")
        print()


def slippage(df: pd.DataFrame, label: str) -> None:
    """Entry slippage proxy: |entry - (initial_sl +/- 1.00)| vs configured 1.00."""
    d = df.copy()
    d["configured"] = 10 * 0.01  # initial_sl_pips * pip
    d["sl_dist"] = (d.final_sl - d.entry).abs()
    # initial risk = |entry - initial_sl|
    d["init_risk"] = (d.initial_sl - d.entry).abs()
    print(f"\n--- {label}: initial risk per trade (should be 1.00 everywhere) ---")
    print(f"  min {d.init_risk.min():.2f}   median {d.init_risk.median():.2f}   "
          f"max {d.init_risk.max():.2f}   mean {d.init_risk.mean():.2f}")
    over = (d.init_risk > 1.05).mean() * 100
    print(f"  trades where real risk exceeded 1.05 (=5% slippage): {over:.1f}%")

    # exit slippage on losers: how far past final_sl did we exit?
    lose = d[d.profit < 0].copy()
    if len(lose):
        expected = lose.final_sl
        actual = lose.exit_price
        past = ((actual - expected) * lose.direction.map({"BUY": -1, "SELL": 1})).abs()
        print(f"  losers exiting beyond their SL: {(past > 0.02).mean()*100:.1f}%  "
              f"median excess {past.median():.2f}  max {past.max():.2f}")


def main() -> None:
    xm_path = ROOT / "analysis" / "broker-compare" / "xm.csv"
    va_path = ROOT / "analysis" / "broker-compare" / "vantage.csv"

    xm = load(xm_path, "XM")
    va = load(va_path, "Vantage")

    start = xm.opened_at.min()
    end = xm.opened_at.max()

    print("=" * 78)
    print("SAME STRATEGY, TWO BROKERS")
    print("=" * 78)
    print(f"XM run        : {start} .. {end}   ({len(xm)} trades, broker time)")
    print(f"Vantage run   : {va.opened_at.min()} .. {va.opened_at.max()}  ({len(va)} trades)")
    print("NOTE: the two runs do not overlap in time, so 'VM all' is the honest")
    print("      Vantage baseline. An hour-by-hour split follows.")

    show([
        stats(xm, "XM"),
        stats(va, "Vantage(all)"),
    ])

    # Hour-of-day: does XM's run just happen to be a bad hour?
    print("\n" + "=" * 78)
    print("PER HOUR (broker time) — is XM's window simply a bad hour?")
    print("=" * 78)
    print(f"{'hour':<6}{'XM n':>6}{'XM net':>10}{'XM win%':>9}   "
          f"{'VA n':>7}{'VA net':>10}{'VA win%':>9}")
    for h in range(24):
        x = xm[xm.opened_at.dt.hour == h]
        v = va[va.opened_at.dt.hour == h]
        if len(x) == 0 and len(v) == 0:
            continue
        def cell(d):
            if len(d) == 0:
                return f"{0:>6}{0.0:>10.2f}{0.0:>9.1f}"
            return (f"{len(d):>6}{d.profit.sum():>10.2f}"
                    f"{100*(d.profit>0).mean():>9.1f}")
        xc = (f"{len(x):>6}{x.profit.sum():>10.2f}"
              f"{100*(x.profit>0).mean() if len(x) else 0:>9.1f}")
        print(f"{h:02d}:00 {xc}   {cell(v)}")

    slippage(xm, "XM")
    slippage(va, "Vantage (all)")

    print("\n" + "=" * 78)
    print("P&L DISTRIBUTION")
    print("=" * 78)
    for label, df in (("XM", xm), ("Vantage(all)", va)):
        b = pd.cut(df.profit, [-1000, -5, -2, 0, 2, 5, 1000],
                   labels=["<-5", "-5..-2", "-2..0", "0..2", "2..5", ">5"])
        vc = df.groupby(b, observed=False).profit.agg(["count", "sum"])
        tot = df.profit.sum()
        print(f"\n  {label}   (net {tot:+.2f})")
        for idx, row in vc.iterrows():
            n = int(row["count"])
            if n == 0:
                continue
            share = 100.0 * n / len(df)
            print(f"    {str(idx):<9} n={n:>5}  {share:>5.1f}%   sum=${row['sum']:>9.2f}")

    # The key question: win-rate needed to break even given the payoff
    print("\n" + "=" * 78)
    print("BREAK-EVEN MATH (measured, not theoretical)")
    print("=" * 78)
    for label, df in (("XM", xm), ("Vantage(all)", va)):
        st = stats(df, label)
        if st["avg_win"] <= 0 or st["avg_loss"] >= 0:
            continue
        payoff = st["avg_win"] / abs(st["avg_loss"])
        needed = 100.0 / (1.0 + payoff)
        gap = st["win_pct"] - needed
        verdict = "OK" if gap >= 0 else f"SHORT by {-gap:.1f}pp"
        print(f"  {label:<14} payoff {payoff:>5.2f}:1   needs {needed:>5.1f}% win   "
              f"actual {st['win_pct']:>5.1f}%   {verdict}")


if __name__ == "__main__":
    main()
