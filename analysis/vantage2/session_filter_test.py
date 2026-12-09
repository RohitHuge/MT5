"""The EA's SessionAllowed() works in UTC. The CSV is broker time (UTC+2).

So before proposing a code change, check whether the EXISTING session_filter
options already cut the bad blocks. If OCO_SESS_LONDON_NY does the job, that
is a one-line config change, not a new engine.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "analysis" / "vantage2" / "oco_trades_v3.csv"

BROKER_UTC_OFFSET = 2


def load() -> pd.DataFrame:
    d = pd.read_csv(CSV).drop_duplicates(subset=["ticket", "closed_at"])
    d["opened_at"] = pd.to_datetime(d["opened_at"], format="%Y.%m.%d %H:%M:%S")
    d["broker_hour"] = d.opened_at.dt.hour
    d["utc_hour"] = (d.broker_hour - BROKER_UTC_OFFSET) % 24
    d["date"] = d.opened_at.dt.date
    d = d[d.date.astype(str) != "2026-12-04"]
    return d


def allowed(utc_h: int, mode: str) -> bool:
    """Mirror of OcoStrategy::SessionAllowed()."""
    if mode == "ALL":
        return True
    if mode == "OFF":
        return False
    london = 7 <= utc_h < 16
    ny = 12 <= utc_h < 21
    if mode == "LONDON_NY":
        return london or ny
    if mode == "NY_ONLY":
        return ny
    if mode == "LONDON_ONLY":
        return london
    return False


def main() -> None:
    d = load()
    print("=" * 100)
    print("TIMEZONE CHECK")
    print("=" * 100)
    print("  CSV timestamps are BROKER time. Vantage broker = UTC+2.")
    print("  The EA's SessionAllowed() compares against TimeGMT().")
    print("  So broker hour H == UTC hour H-2.")
    print()
    print("  The blocks the data says lose money (broker time):")
    for name, hrs in (("07-09", [7, 8, 9]), ("18-21", [18, 19, 20, 21])):
        utc = [((h - BROKER_UTC_OFFSET) % 24) for h in hrs]
        print(f"    broker {name:<8} -> UTC {utc}")

    print()
    print("=" * 100)
    print("WHAT EACH EXISTING session_filter DOES  (no code change)")
    print("=" * 100)
    print(f"{'filter':<14}{'broker hours kept':<26}{'trades':>8}{'net $':>10}"
          f"{'win%':>7}{'PF':>7}")
    for mode in ("ALL", "LONDON_ONLY", "NY_ONLY", "LONDON_NY"):
        s = d[d.utc_hour.apply(lambda h: allowed(h, mode))]
        if not len(s):
            continue
        w, l = s[s.profit > 0], s[s.profit <= 0]
        pf = w.profit.sum() / max(1e-9, abs(l.profit.sum()))
        kept = sorted(set(((s.utc_hour + BROKER_UTC_OFFSET) % 24).tolist()))
        # compress into ranges for readability
        print(f"{mode:<14}{str(kept):<26}{len(s):>8}{s.profit.sum():>10.2f}"
              f"{100*len(w)/len(s):>7.1f}{pf:>7.2f}")

    print()
    print("=" * 100)
    print("WHAT LONDON_NY ACTUALLY DROPS (broker hours)")
    print("=" * 100)
    kept_h = {b for b in range(24) if allowed((b - BROKER_UTC_OFFSET) % 24, "LONDON_NY")}
    dropped = sorted(set(range(24)) - kept_h)
    print(f"  kept in broker time   {sorted(kept_h)}")
    print(f"  dropped in broker time {dropped}")
    print()
    dropped_df = d[d.broker_hour.isin(dropped)]
    print(f"  those dropped hours contributed {len(dropped_df)} trades, "
          f"net {dropped_df.profit.sum():+.2f}")
    print()
    print("  per-hour inside the dropped set:")
    for h in dropped:
        g = d[d.broker_hour == h]
        if len(g):
            print(f"    broker {h:02d}:00 (UTC {(h-2)%24:02d})  "
                  f"n={len(g):>4}  net={g.profit.sum():>+9.2f}")

    print()
    print("=" * 100)
    print("RESULT SUMMARY")
    print("=" * 100)
    base = d.profit.sum()
    s = d[d.utc_hour.apply(lambda h: allowed(h, "LONDON_NY"))]
    print(f"  session_filter = 0 (ALL)      n={len(d):>5}  net={base:>+9.2f}")
    print(f"  session_filter = 1 (LONDON_NY) n={len(s):>5}  net={s.profit.sum():>+9.2f}"
          f"   improvement {s.profit.sum()-base:>+9.2f}")
    print()
    print("  -> if this is positive, the fix is a config flip, not new code.")


if __name__ == "__main__":
    main()
