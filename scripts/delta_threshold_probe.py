"""Find a cleaning threshold that leaves a plausible gold series."""
from __future__ import annotations
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, PROD_REST
from experiments.delta.data import CandleStore, to_bar


def clean_full(bars, max_range_mult=8.0, dev_pct=0.4, max_gap=15.0):
    """Range filter + rolling-median price filter + absolute gap filter."""
    med = statistics.median(b["high"] - b["low"] for b in bars)
    out = []
    prev = bars[0]["close"]
    n_range = n_price = n_gap = 0
    for i, b in enumerate(bars):
        lo, hi = max(0, i - 61), min(len(bars), i + 62)
        rmed = statistics.median(x["close"] for x in bars[lo:hi])
        bad = False
        if (b["high"] - b["low"]) > med * max_range_mult:
            bad = True; n_range += 1
        elif rmed > 0 and abs(b["close"] - rmed) / rmed * 100 > dev_pct:
            bad = True; n_price += 1
        elif abs(b["close"] - prev) > max_gap:
            bad = True; n_gap += 1
        if bad:
            out.append({"ts": b["ts"], "open": prev, "high": prev, "low": prev,
                        "close": prev, "volume": 0.0})
        else:
            out.append(b); prev = b["close"]
    return out, (n_range, n_price, n_gap)


client = DeltaClient(PROD_REST)
store = CandleStore(client, namespace="prod")
end = int(datetime.now(tz=timezone.utc).timestamp())
rows = store.fetch("XAUTUSD", "1m", end - 30 * 86400, end)
raw = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])
print(f"raw bars={len(raw)} over 30 days")
print(f"RAW price range: {min(b['low'] for b in raw):.2f} .. {max(b['high'] for b in raw):.2f}\n")

for dev, gap in ((0.4, 15.0), (0.2, 10.0), (0.15, 8.0), (0.1, 5.0)):
    out, (a, b_, c) = clean_full(raw, dev_pct=dev, max_gap=gap)
    moves = [abs(out[i]["close"] - out[i-1]["close"]) for i in range(1, len(out))]
    span = max(x["high"] for x in out) - min(x["low"] for x in out)
    print(f"dev={dev}% gap=${gap}: neutralised range={a} price={b_} gap={c} "
          f"| max_move=${max(moves):.2f} p999=${sorted(moves)[int(len(moves)*0.999)]:.2f} "
          f"| price span=${span:.2f}")
