"""Probe: how bad is Delta's 1m candle feed, and can it be cleaned?

`clean_bars()` only catches wide *ranges*. It misses phantom prints where a bar
has a normal range but sits at a wildly wrong price (e.g. close 3251 -> 3659).
This script measures that and evaluates a rolling-median price filter.
"""
from __future__ import annotations
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, PROD_REST
from experiments.delta.data import CandleStore, clean_bars, to_bar


def rolling_price_filter(bars: list[dict], window: int = 61,
                         max_dev_pct: float = 0.4) -> tuple[list[dict], int]:
    """Neutralise bars whose close deviates > max_dev_pct from the rolling median.

    Catches phantom prints that pass the range filter: a bar can have a tight
    high-low range yet sit $100 off the true price.
    """
    out = bars[:]
    bad = 0
    prev_close = bars[0]["close"]
    for i in range(len(out)):
        lo = max(0, i - window)
        hi = min(len(out), i + window + 1)
        med = statistics.median(out[j]["close"] for j in range(lo, hi))
        if med > 0 and abs(out[i]["close"] - med) / med * 100 > max_dev_pct:
            out[i] = {"ts": out[i]["ts"], "open": prev_close, "high": prev_close,
                      "low": prev_close, "close": prev_close, "volume": 0.0}
            bad += 1
        else:
            prev_close = out[i]["close"]
    return out, bad


client = DeltaClient(PROD_REST)
store = CandleStore(client, namespace="prod")
end = int(datetime.now(tz=timezone.utc).timestamp())
rows = store.fetch("XAUTUSD", "1m", end - 3 * 86400, end)
raw = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])

med_range = statistics.median(b["high"] - b["low"] for b in raw)
print(f"raw bars={len(raw)}  median_range=${med_range:.2f}")
print(f"price range RAW: {min(b['low'] for b in raw):.2f} .. {max(b['high'] for b in raw):.2f} "
      f"(span ${max(b['high'] for b in raw)-min(b['low'] for b in raw):.2f})")

# step 1: existing range filter
s1 = clean_bars(raw, max_range_mult=8.0, verbose=True)
moves = [abs(s1[i]["close"] - s1[i-1]["close"]) for i in range(1, len(s1))]
print(f"after range filter: max close-to-close move ${max(moves):.2f}")

# step 2: rolling price filter
s2, bad = rolling_price_filter(s1, window=61, max_dev_pct=0.4)
moves2 = [abs(s2[i]["close"] - s2[i-1]["close"]) for i in range(1, len(s2))]
print(f"after price filter: neutralised {bad} more, "
      f"max close-to-close move ${max(moves2):.2f}")
print(f"price range CLEAN: {min(b['low'] for b in s2):.2f} .. {max(b['high'] for b in s2):.2f} "
      f"(span ${max(b['high'] for b in s2)-min(b['low'] for b in s2):.2f})")

print("\n--- largest moves after BOTH filters ---")
mm = sorted(((abs(s2[i]["close"] - s2[i-1]["close"]), i) for i in range(1, len(s2))), reverse=True)
for mv, i in mm[:6]:
    t = datetime.fromtimestamp(s2[i]["ts"], tz=timezone.utc)
    print(f"{t:%Y-%m-%d %H:%M} {s2[i-1]['close']:.2f} -> {s2[i]['close']:.2f}  ${mv:.2f}")
