"""Is the link stable enough for a 15-minute live run?"""
import time
import urllib.request

URL = "https://cdn-ind.testnet.deltaex.org/v2/tickers/XAUTUSD"
bad = 0
for i in range(8):
    t0 = time.time()
    try:
        with urllib.request.urlopen(URL, timeout=10) as r:
            r.read(50)
        ms = (time.time() - t0) * 1000
        if ms > 2000:
            bad += 1
        print(f"{i}  {ms:6.0f} ms")
    except Exception as exc:
        bad += 1
        print(f"{i}  ERR {type(exc).__name__}")
    time.sleep(1)
print(f"slow/failed: {bad}/8")
