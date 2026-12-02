"""Compare 1m vs 1d candles: where is the corruption?"""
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

print("=== DAILY candles (30d) ===")
rows = store.fetch("XAUTUSD", "1d", start, end)
d = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])
for b in d:
    t = datetime.fromtimestamp(b["ts"], tz=timezone.utc)
    print(f"{t:%Y-%m-%d} O={b['open']:8.2f} H={b['high']:8.2f} L={b['low']:8.2f} "
          f"C={b['close']:8.2f} range=${b['high']-b['low']:7.2f} vol={b['volume']:.0f}")

print("\n=== per-day, 1m candles: does the day's 1m range match the daily bar? ===")
rows1 = store.fetch("XAUTUSD", "1m", start, end)
m = sorted((to_bar(r) for r in rows1), key=lambda b: b["ts"])
from collections import defaultdict
by_day = defaultdict(list)
for b in m:
    day = datetime.fromtimestamp(b["ts"], tz=timezone.utc).strftime("%Y-%m-%d")
    by_day[day].append(b)

daily = {datetime.fromtimestamp(b["ts"], tz=timezone.utc).strftime("%Y-%m-%d"): b for b in d}
print(f"{'day':12} {'1m_low':>9} {'1m_high':>9} {'1m_span':>8} | {'1d_low':>9} {'1d_high':>9} {'1d_span':>8}  verdict")
for day in sorted(by_day):
    bars = by_day[day]
    lo = min(b["low"] for b in bars)
    hi = max(b["high"] for b in bars)
    span = hi - lo
    dd = daily.get(day)
    if dd:
        dspan = dd["high"] - dd["low"]
        ok = "OK" if span < dspan * 3 + 5 else "CORRUPT"
        print(f"{day:12} {lo:9.2f} {hi:9.2f} {span:8.2f} | {dd['low']:9.2f} {dd['high']:9.2f} {dspan:8.2f}  {ok}")
    else:
        print(f"{day:12} {lo:9.2f} {hi:9.2f} {span:8.2f} | (no daily bar)")
