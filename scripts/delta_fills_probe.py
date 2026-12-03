"""Extract just the price/side fields from fills - used to reconcile exits."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient
from experiments.delta.config import load_settings

s = load_settings()
c = DeltaClient(s.api_key, s.api_secret, s.rest_url)
c.sync_clock()

prod = c.product(s.symbol)
pid = (prod.get("result") or prod)["id"]

fills = c.fills(product_id=pid)
if isinstance(fills, dict):
    fills = fills.get("result", fills)

print(f"fills: {len(fills)}\n")
print(f"{'created_at':26s} {'side':5s} {'size':>5s} {'price':>10s} {'pnl':>12s}")
for f in fills:
    print(f"{str(f.get('created_at'))[:25]:26s} "
          f"{str(f.get('side')):5s} {str(f.get('size')):>5s} "
          f"{str(f.get('price')):>10s} {str(f.get('meta_data',{}).get('pnl')):>12s}")
