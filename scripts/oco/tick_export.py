"""Download XAUUSD tick history from the local MT5 terminal.

copy_ticks_range pulls from the broker's tick server, not just the local
cache, so historical intraday ticks are available without any EA-side logging.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import MetaTrader5 as mt5
import pandas as pd

OUT = Path(r"E:\PROJECTS\MT5\analysis\ticks")
OUT.mkdir(parents=True, exist_ok=True)

SYMBOL = "XAUUSD"

DAYS = [
    datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc),
    datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc),
    datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc),
    datetime(2026, 11, 17, 0, 0, tzinfo=timezone.utc),
    datetime(2026, 11, 16, 0, 0, tzinfo=timezone.utc),
]


def main() -> int:
    if not mt5.initialize():
        print("init failed:", mt5.last_error())
        return 1
    info = mt5.terminal_info()
    acc = mt5.account_info()
    print(f"terminal build={info.build} connected={info.connected}")
    print(f"account={acc.login} balance={acc.balance} server={acc.server}")

    if not mt5.symbol_select(SYMBOL, True):
        print("symbol_select failed")
        return 1

    total = 0
    for start in DAYS:
        end = start + timedelta(days=1)
        ticks = mt5.copy_ticks_range(SYMBOL, start, end, mt5.COPY_TICKS_ALL)
        if ticks is None or len(ticks) == 0:
            print(f"{start:%Y-%m-%d}: no ticks  err={mt5.last_error()}")
            continue

        df = pd.DataFrame(ticks)
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
        df["time_ms"] = pd.to_datetime(df["time_msc"], unit="ms", utc=True)
        df = df[["time_ms", "time", "bid", "ask", "last", "volume", "flags"]]
        df = df.rename(columns={"time_ms": "ts"})
        df = df.drop(columns=["time"])

        path = OUT / f"{SYMBOL}_{start:%Y-%m-%d}.csv"
        df.to_csv(path, index=False)
        spread = (df["ask"] - df["bid"]) * 100  # points
        print(
            f"{start:%Y-%m-%d}: {len(df):>7} ticks  "
            f"{df['ts'].min():%H:%M}..{df['ts'].max():%H:%M} UTC  "
            f"spread med={spread.median():.1f} pts  px {df['bid'].min():.2f}-{df['ask'].max():.2f}"
            f"  -> {path.name}"
        )
        total += len(df)

    mt5.shutdown()
    print(f"\ntotal ticks written: {total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
