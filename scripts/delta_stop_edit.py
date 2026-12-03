"""Can we MOVE a stop? Trailing depends entirely on this.

The round trip showed:
  * bracket_stop_loss_price works and creates a resting sell-stop
  * a standalone stop_loss_order is rejected (only limit_order/market_order allowed)

So the stop must be edited in place. This tests the edit path, then closes.
"""
from __future__ import annotations
import json
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, DeltaError
from experiments.delta.config import load_settings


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


s = load_settings()
if s.env != "testnet":
    sys.exit(f"refusing: env={s.env}")
c = DeltaClient(s.api_key, s.api_secret, s.rest_url)
prod = c.product(s.symbol)
pid = (prod.get("result") or prod)["id"]
cv = 0.001

t = (c.ticker(s.symbol).get("result") or c.ticker(s.symbol))
q = t.get("quotes") or {}
ask = float(q.get("best_ask") or t.get("close"))
print(f"product {pid}  ask {ask:.2f}")

opened = False
try:
    # 1. open with a wide bracket stop so it will not trigger
    wide = round(ask - 20.0, 2)
    print(f"\n[1] buy 1 with bracket stop {wide:.2f}")
    r = c.place_order({"product_id": pid, "size": 1, "side": "buy",
                       "order_type": "market_order",
                       "bracket_stop_loss_price": str(wide)})
    r = r.get("result", r) if isinstance(r, dict) else r
    opened = True
    entry = float(r["average_fill_price"])
    print(f"    filled {entry:.2f}")

    time.sleep(2)
    orders = as_list(c.open_orders(product_id=pid))
    stop = next((o for o in orders if o.get("stop_price")), None)
    print(f"    resting stop: id={stop.get('id')} price={stop.get('stop_price')} "
          f"type={stop.get('order_type')} size={stop.get('size')} state={stop.get('state')}")

    # 2. try to move it up by $1
    target = round(entry - 1.00, 2)
    print(f"\n[2] move stop to {target:.2f} ({target - entry:+.2f} vs entry)")

    attempts = [
        ("PUT /v2/orders (id+product+size+stop_price)",
         lambda: c._request("PUT", "/v2/orders",
                            body={"id": stop["id"], "product_id": pid, "size": 1,
                                  "stop_price": str(target)}, signed=True)),
        ("PUT /v2/orders (order_id)",
         lambda: c._request("PUT", "/v2/orders",
                            body={"order_id": stop["id"], "product_id": pid, "size": 1,
                                  "stop_price": str(target)}, signed=True)),
        ("PUT /v2/orders (bracket_stop_loss_price)",
         lambda: c._request("PUT", "/v2/orders",
                            body={"id": stop["id"], "product_id": pid, "size": 1,
                                  "bracket_stop_loss_price": str(target)}, signed=True)),
    ]
    moved = False
    for label, fn in attempts:
        try:
            res = fn()
            print(f"    OK  {label} -> {json.dumps(res, default=str)[:220]}")
            moved = True
            break
        except DeltaError as exc:
            print(f"    FAIL {label} -> HTTP {exc.status}: {str(exc)[:180]}")

    time.sleep(1)
    orders = as_list(c.open_orders(product_id=pid))
    stop2 = next((o for o in orders if o.get("stop_price")), None)
    if stop2:
        before = float(stop.get("stop_price"))
        after = float(stop2["stop_price"]) if stop2.get("stop_price") else 0
        print(f"\n    stop now: {after:.2f}  (was {before:.2f})  "
              f"{'MOVED' if abs(after-before) > 0.005 else 'UNCHANGED'}")

finally:
    if opened:
        print("\n[3] closing")
        try:
            c.place_order({"product_id": pid, "size": 1, "side": "sell",
                           "order_type": "market_order", "reduce_only": True})
            print("    closed")
        except DeltaError as exc:
            print(f"    close failed: {exc}")
        time.sleep(1)
        try:
            c.cancel_all(product_id=pid)
        except DeltaError:
            pass
        print("\n    final orders:",
              len(as_list(c.open_orders(product_id=pid))))
        for row in as_list(c.balances()):
            if row.get("asset_symbol") == "USD":
                print(f"    USD balance {row['balance']}")
