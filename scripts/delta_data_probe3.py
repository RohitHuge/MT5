"""Is XAUTUSD's price series plausible for a gold-tracking token?

Sanity checks:
  * daily range as % of price  (real gold ~0.5-2%; >5% is suspicious)
  * volume vs range correlation (thin volume + huge range = bad prints)
  * intraday path monotonicity (does price walk, or teleport?)
"""
from __future__ import annotations
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, PROD_REST
from experiments.delta.data import CandleStore, to_bar

client = DeltaClient(PROD_REST)
store = CandleStore(client, namespace="prod")
end = int(datetime.now(tz=timezone.utc).timestamp())
start = end - 30 * 86400

rows = store.fetch("XAUTUSD", "1d", start, end)
d = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])

print(f"{'day':12} {'close':>9} {'range$':>8} {'range%':>7} {'volume':>12}  flag")
suspicious = 0
for b in d:
    t = datetime.fromtimestamp(b["ts"], tz=timezone.utc)
    rng = b["high"] - b["low"]
    pct = rng / b["close"] * 100
    flag = ""
    if pct > 5:
        flag = "!! >5% daily range"
        suspicious += 1
    elif pct > 3:
        flag = "! >3%"
    print(f"{t:%Y-%m-%d} {b['close']:9.2f} {rng:8.2f} {pct:6.2f}% {b['volume']:12.0f}  {flag}")

print(f"\ndays with >5% range: {suspicious}/{len(d)}")

# volume vs range: bad prints usually show low volume with wide range
pairs = sorted(((b["volume"], b["high"] - b["low"]) for b in d))
print("\nlowest-volume 5 days vs their range:")
for v, r in pairs[:5]:
    print(f"  vol={v:>12.0f}  range=${r:8.2f}")
print("highest-volume 5 days vs their range:")
for v, r in pairs[-5:]:
    print(f"  vol={v:>12.0f}  range=${r:8.2f}")

# how much of the daily range happens in a handful of 1m bars?
print("\n=== 1m path check on the worst day ===")
worst = max(d, key=lambda b: b["high"] - b["low"])
day_str = datetime.fromtimestamp(worst["ts"], tz=timezone.utc).strftime("%Y-%m-%d")
rows1 = store.fetch("XAUTUSD", "1m", worst["ts"], worst["ts"] + 86400)
m = sorted((to_bar(r) for r in rows1), key=lambda b: b["ts"])
print(f"day={day_str} daily range=${worst['high']-worst['low']:.2f} bars={len(m)}")
moves = sorted(((abs(m[i]["close"] - m[i-1]["close"]), i) for i in range(1, len(m))), reverse=True)
print(f"largest 1m moves: {[round(x[0],2) for x in moves[:8]]}")
total_move = sum(x[0] for x in moves)
print(f"sum of all absolate 1m moves = ${total_move:.2f} (vs range ${worst['high']-worst['low']:.2f})")
