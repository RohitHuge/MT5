import json
import time
import urllib.request

URL = "https://api.india.delta.exchange/v2/tickers/XAUTUSD"
for i in range(6):
    t0 = time.time()
    try:
        with urllib.request.urlopen(URL, timeout=10) as r:
            d = json.loads(r.read().decode())["result"]
        print(f"{i}: {time.time()-t0:.2f}s  mark={d.get('mark_price')}")
    except Exception as exc:
        print(f"{i}: ERR {type(exc).__name__}: {exc} after {time.time()-t0:.2f}s")
    time.sleep(1)
