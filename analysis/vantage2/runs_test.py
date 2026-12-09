"""Correct the clustering test.

My earlier 'expected mean losing run' formula was wrong. For independent
Bernoulli trials with loss probability q, the expected length of a loss run
is 1/(1-q), not (1-q)/q. Let me verify and also run a proper runs test.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "analysis" / "vantage2" / "oco_trades_v3.csv"


def load() -> pd.DataFrame:
    d = pd.read_csv(CSV).drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["date"] = d.opened_at.dt.date
    d = d[d.date.astype(str) != "2026-12-04"].sort_values("opened_at")
    d["win"] = (d.profit > 0).astype(int)
    return d.reset_index(drop=True)


def main() -> None:
    d = load()
    w = d.win.values
    n = len(w)
    p_win = w.mean()
    q = 1 - p_win

    print("=" * 92)
    print("RUNS TEST — are losses independent or clustered?")
    print("=" * 92)

    # observed runs
    runs = 1 + int((w[1:] != w[:-1]).sum())
    n1, n0 = int(w.sum()), int((1 - w).sum())

    # expected runs and variance for a random sequence
    exp_runs = 1 + (2 * n1 * n0) / n
    var_runs = (2 * n1 * n0 * (2 * n1 * n0 - n)) / (n * n * (n - 1))
    z = (runs - exp_runs) / np.sqrt(var_runs)

    print(f"  n={n}  wins={n1}  losses={n0}  win rate={100*p_win:.1f}%")
    print(f"  observed runs        {runs}")
    print(f"  expected if random   {exp_runs:.1f}")
    print(f"  z-score              {z:+.2f}")
    print(f"  -> {'INDEPENDENT (no clustering)' if abs(z) < 1.96 else 'CLUSTERED'}")
    print()
    print("  |z| < 1.96 means the sequence is indistinguishable from coin flips.")
    print("  So 'stop after N losses' has nothing to exploit.")

    # correct mean run lengths
    def mean_runs(seq, val):
        out, cur = [], 0
        for x in seq:
            if x == val:
                cur += 1
            else:
                if cur:
                    out.append(cur)
                cur = 0
        if cur:
            out.append(cur)
        return np.mean(out) if out else 0, (max(out) if out else 0)

    ml, xl = mean_runs(w, 0)
    mw, xw = mean_runs(w, 1)
    print()
    print(f"  mean losing run   observed {ml:.2f}   "
          f"expected 1/(1-q) = {1/(1-q):.2f}")
    print(f"  mean winning run  observed {mw:.2f}   "
          f"expected 1/(1-p) = {1/(1-p_win):.2f}")
    print(f"  longest losing run {xl}   longest winning run {xw}")

    print()
    print("=" * 92)
    print("AUTOCORRELATION — does the previous trade predict the next?")
    print("=" * 92)
    for lag in (1, 2, 3, 5, 10):
        c = np.corrcoef(w[:-lag], w[lag:])[0, 1]
        print(f"  lag {lag:>2}: correlation {c:+.4f}")
    print()
    print("  Any value near 0 means no predictive power at that lag.")


if __name__ == "__main__":
    main()
