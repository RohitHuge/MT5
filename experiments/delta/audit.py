"""Data-quality audit for Delta candles.

Detects phantom wicks / bad prints: bars whose high or low deviates from the
neighbouring closes by more than a threshold, or where (high-low) dwarfs the
recent median range.

    python -m delta.audit --symbol XAUTUSD --resolution 1m \
        --from 2026-11-16 --to 2026-11-20
"""
from __future__ import annotations

import argparse
import statistics
from datetime import datetime, timezone

from .client import DeltaClient
from .config import load_settings
from .data import CandleStore, to_bar
from .oco import _ts


def main() -> None:
    s = load_settings()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--symbol", default="XAUTUSD")
    ap.add_argument("--resolution", default="1m")
    ap.add_argument("--from", dest="start", default="2026-11-16")
    ap.add_argument("--to", dest="end", default="2026-11-20")
    ap.add_argument("--range-mult", type=float, default=10.0,
                    help="flag bars whose range exceeds N x median range")
    ap.add_argument("--wick-mult", type=float, default=10.0,
                    help="flag bars whose wick exceeds N x median range")
    args = ap.parse_args()

    c = DeltaClient(s.rest_url)
    store = CandleStore(c)
    start = _ts(args.start)
    end = _ts(args.end, end_of_day=True)

    rows = store.get_or_fetch(args.symbol, args.resolution, start, end)
    bars = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])
    if not bars:
        print("no data")
        return

    ranges = [b["high"] - b["low"] for b in bars]
    med = statistics.median(ranges)
    p99 = statistics.quantiles(ranges, n=100)[98]

    print(f"symbol={args.symbol} {args.resolution} bars={len(bars)}")
    print(f"median range : {med:.4f}")
    print(f"p99 range    : {p99:.4f}")

    bad = []
    for i, b in enumerate(bars):
        rng = b["high"] - b["low"]
        upper_wick = b["high"] - max(b["open"], b["close"])
        lower_wick = min(b["open"], b["close"]) - b["low"]

        reason = ""
        if med > 0 and rng > args.range_mult * med:
            reason = f"range {rng:.2f} = {rng / med:.0f}x median"
        elif med > 0 and lower_wick > args.wick_mult * med:
            reason = f"lower wick {lower_wick:.2f} = {lower_wick / med:.0f}x median"
        elif med > 0 and upper_wick > args.wick_mult * med:
            reason = f"upper wick {upper_wick:.2f} = {upper_wick / med:.0f}x median"
        if reason:
            bad.append((i, b, reason))

    print(f"suspicious   : {len(bad)} bars ({len(bad) / len(bars) * 100:.2f}%)\n")

    for i, b, reason in bad[:25]:
        ts = datetime.fromtimestamp(b["ts"], tz=timezone.utc)
        print(f"  bar {i:>6} {ts:%Y-%m-%d %H:%M} "
              f"O={b['open']:.2f} H={b['high']:.2f} L={b['low']:.2f} C={b['close']:.2f} "
              f"V={b['volume']:.0f}")
        print(f"          {reason}")
        if i > 0:
            p = bars[i - 1]
            print(f"          prev close {p['close']:.2f}")
    if len(bad) > 25:
        print(f"  ... {len(bad) - 25} more")

    # Volume on suspicious bars vs normal
    if bad:
        bad_vol = [b["volume"] for _, b, _ in bad]
        all_vol = [b["volume"] for b in bars]
        print(f"\nmedian volume on suspicious bars: {statistics.median(bad_vol):.0f}")
        print(f"median volume overall           : {statistics.median(all_vol):.0f}")


if __name__ == "__main__":
    main()
