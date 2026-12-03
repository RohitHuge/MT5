"""Is the Delta link just slow right now, or is it us?"""
import time
import urllib.request

URLS = {
    "delta testnet": "https://cdn-ind.testnet.deltaex.org/v2/tickers/XAUTUSD",
    "delta prod": "https://api.india.delta.exchange/v2/tickers/XAUTUSD",
    "example": "https://example.com",
}

for label, url in URLS.items():
    print(f"--- {label} ---")
    for i in range(4):
        t0 = time.time()
        try:
            with urllib.request.urlopen(url, timeout=20) as r:
                r.read(200)
            print(f"  {i}: {(time.time()-t0)*1000:.0f} ms")
        except Exception as exc:
            print(f"  {i}: ERR {type(exc).__name__} after {(time.time()-t0)*1000:.0f} ms")
        time.sleep(1)
