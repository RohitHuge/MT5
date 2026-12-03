"""Confirm balance + flat state with retries (network is flaky right now)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, DeltaError
from experiments.delta.config import load_settings

s = load_settings()
c = DeltaClient(s.api_key, s.api_secret, s.rest_url)
print("clock offset:", c.sync_clock())

prod = c.product(s.symbol)
pid = (prod.get("result") or prod)["id"]


def as_list(x):
    if isinstance(x, list):
        return x
    if isinstance(x, dict):
        r = x.get("result")
        if isinstance(r, list):
            return r
        if isinstance(r, dict):
            return [r]
        if "size" in x:
            return [x]
    return []


def retry(label, fn, n=5):
    for i in range(n):
        try:
            return fn()
        except Exception as exc:
            print(f"  {label} retry {i}: {type(exc).__name__} {str(exc)[:70]}")
            time.sleep(3)
    return None


bal = retry("balances", c.balances)
if bal:
    for r in as_list(bal):
        if r.get("asset_symbol") == "USD":
            print(f"USD balance={r['balance']} available={r['available_balance']}")

pos = retry("positions", lambda: c.positions(product_id=pid))
if pos is not None:
    total = sum(int(float(r.get("size") or 0)) for r in as_list(pos))
    print(f"position size = {total}")

oo = retry("orders", lambda: c.open_orders(product_id=pid))
if oo is not None:
    print(f"open orders = {len(as_list(oo))}")
