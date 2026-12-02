"""Find a usable data source: try the spot index and other resolutions."""
from __future__ import annotations
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, PROD_REST
from experiments.delta.data import CandleStore, to_bar

client = DeltaClient(PROD_REST)
store = CandleStore(client, namespace="prod")
end = int(datetime.now(tz=timezone.utc).timestamp())
start = end - 7 * 86400


def quality(symbol, res, days=7):
    try:
        rows = store.fetch(symbol, res, end - days * 86400, end)
    except Exception as exc:
        print(f"{symbol:14} {res:4}  ERROR {exc}")
        return
    if not rows:
        print(f"{symbol:14} {res:4}  no data")
        return
    b = sorted((to_bar(r) for r in rows), key=lambda x: x["ts"])
    rng = [x["high"] - x["low"] for x in b]
    moves = [abs(b[i]["close"] - b[i-1]["close"]) for i in range(1, len(b))]
    med = statistics.median(rng) or 0.0001
    p99 = sorted(rng)[int(len(rng) * 0.99)]
    maxmove = max(moves) if moves else 0
    # a clean series: p99 range close to median, no teleports
    ratio = p99 / med if med else 0
    flag = "CLEAN" if (ratio < 15 and maxmove < 30) else "corrupt"
    print(f"{symbol:14} {res:4} bars={len(b):>5} med=${med:7.2f} p99=${p99:8.2f} "
          f"ratio={ratio:7.1f} max1move=${maxmove:8.2f}  {flag}")


print("=== 7-day quality by symbol/resolution ===")
for sym in ("XAUTUSD", ".DEXAUTUSD"):
    for res in ("1m", "5m", "15m", "1h"):
        quality(sym, res)

print("\n=== trading symbols containing XAU/gold ===")
try:
    prods = client.products() if hasattr(client, "products") else []
    for p in prods:
        s = p.get("symbol", "")
        if "XAU" in s.upper() or "GOLD" in s.upper():
            print(f"  {s:20} {p.get('contract_type','?'):20} state={p.get('state','?')}")
except Exception as exc:
    print(f"  (products() unavailable: {exc})")
