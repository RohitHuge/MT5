"""Inspect and (if needed) flatten any open XAUTUSD position on testnet."""
from __future__ import annotations
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, DeltaError
from experiments.delta.config import load_settings

s = load_settings()
c = DeltaClient(s.api_key, s.api_secret, s.rest_url)
prod = c.product(s.symbol)
pid = (prod.get("result") or prod)["id"]

print(f"product_id {pid}\n")

raw = c._request("GET", "/v2/positions", params={"product_id": pid}, signed=True)
print("raw type:", type(raw).__name__)
print(json.dumps(raw, indent=2)[:1200] if not isinstance(raw, list) else json.dumps(raw, indent=2)[:1200])

# normalise to a list of dicts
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

rows = as_list(raw)
print(f"\npositions found: {len(rows)}")

for r in rows:
    size = r.get("size")
    print(f"  size={size} entry={r.get('entry_price')} mark={r.get('mark_price')} "
          f"unrealised={r.get('unrealized_pnl')}")

open_sz = sum(int(r.get("size", 0)) for r in rows)
if open_sz:
    print(f"\nclosing {open_sz} contract(s) with reduce_only market order")
    try:
        res = c.place_order({"product_id": pid, "size": abs(open_sz),
                             "side": "sell" if open_sz > 0 else "buy",
                             "order_type": "market_order", "reduce_only": True})
        print("close sent:", json.dumps(res, default=str)[:400])
    except DeltaError as exc:
        print("close FAILED:", exc)

print("\nopen orders:")
try:
    oo = c.open_orders(product_id=pid)
    for o in as_list(oo):
        print(f"  id={o.get('id')} type={o.get('order_type')} side={o.get('side')} "
              f"stop={o.get('stop_price')} size={o.get('size')}")
    if not as_list(oo):
        print("  none")
except DeltaError as exc:
    print("  error:", exc)

print("\nbalances:")
for row in as_list(c.balances()):
    if row.get("asset_symbol") == "USD":
        print(f"  USD balance={row['balance']} available={row['available_balance']}")
