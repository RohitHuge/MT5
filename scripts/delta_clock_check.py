"""Measure clock offset against Delta's server clock."""
import json
import time
import urllib.request

URL = "https://cdn-ind.testnet.deltaex.org/v2/tickers/XAUTUSD"
for _ in range(3):
    t0 = time.time()
    with urllib.request.urlopen(URL, timeout=10) as r:
        data = json.loads(r.read().decode())["result"]
    t1 = time.time()
    srv = int(data.get("timestamp", 0))
    if srv > 10**15:
        srv //= 1_000_000
    elif srv > 10**12:
        srv //= 1_000
    local = (t0 + t1) / 2
    print(f"server={srv}  local={local:.1f}  offset={srv - local:+.1f}s  "
          f"rtt={(t1-t0)*1000:.0f}ms")
    time.sleep(1)
