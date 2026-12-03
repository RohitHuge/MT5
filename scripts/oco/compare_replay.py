"""Compare replay vs live trades, restricted to the window the bot was running.

Node: the EA writes TimeCurrent() into oco_trades.csv, which is broker time
(UTC+2 here). Tick data from copy_ticks_range is true UTC. Subtract 2h from
the CSV to line them up.
"""
import sys
from pathlib import Path

import pandas as pd

LIVE = Path(r"E:\PROJECTS\MT5\analysis\ticks\live_trades_1203.csv")
REPLAY = Path(r"E:\PROJECTS\MT5\analysis\oco-sweeps\replay_1203_base.csv")

BROKER_TO_UTC = pd.Timedelta(hours=2)


def main() -> int:
    live = pd.read_csv(LIVE)
    live["opened_at"] = pd.to_datetime(live["opened_at"], utc=True, format="mixed") - BROKER_TO_UTC
    live["closed_at"] = pd.to_datetime(live["closed_at"], utc=True, format="mixed") - BROKER_TO_UTC
    live = live.sort_values("opened_at").reset_index(drop=True)

    rep = pd.read_csv(REPLAY, parse_dates=["opened_at", "closed_at"])
    rep = rep.sort_values("opened_at").reset_index(drop=True)

    start = live["opened_at"].min()
    end = live["closed_at"].max()
    print(f"live window   {start:%H:%M:%S} .. {end:%H:%M:%S} UTC")
    print(f"live trades   {len(live)}   net {live['profit'].sum():.2f}")
    print(f"replay total  {len(rep)}")

    rep_w = rep[(rep["opened_at"] >= start) & (rep["opened_at"] <= end)].reset_index(drop=True)
    print(f"replay window {len(rep_w)}   net {rep_w['profit'].sum():.2f}")
    print()

    # restrict replay to the live window for a like-for-like comparison
    matched = 0
    diffs = []
    close_diffs = []
    used = set()
    for _, lt in live.iterrows():
        d = (rep_w["opened_at"] - lt["opened_at"]).abs()
        cand = [(i, v.total_seconds()) for i, v in d.items() if i not in used and v.total_seconds() <= 2]
        if not cand:
            continue
        idx = min(cand, key=lambda x: x[1])[0]
        used.add(idx)
        matched += 1
        diffs.append(abs(rep_w.loc[idx, "entry"] - lt["entry"]))
        close_diffs.append(abs((rep_w.loc[idx, "closed_at"] - lt["closed_at"]).total_seconds()))

    print(f"matched (entry within 2s)  {matched} / {len(live)}  ({100*matched/len(live):.1f}%)")
    if diffs:
        s = pd.Series(diffs)
        print(f"entry diff  median {s.median():.3f}  p90 {s.quantile(0.9):.3f}  max {s.max():.3f}")
        c = pd.Series(close_diffs)
        print(f"close dt    median {c.median():.1f}s  p90 {c.quantile(0.9):.1f}s  max {c.max():.1f}s")

    print()
    print("=== per-hour: live vs replay ===")
    lh = live.groupby(live["opened_at"].dt.hour).size()
    rh = rep_w.groupby(rep_w["opened_at"].dt.hour).size()
    for h in sorted(set(lh.index) | set(rh.index)):
        print(f"  {h:02d}:00  live {lh.get(h,0):>4}   replay {rh.get(h,0):>4}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
