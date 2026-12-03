"""Confirm testnet instrument spec + account state before any real order."""
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, DeltaError
from experiments.delta.config import load_settings

s = load_settings()
c = DeltaClient(s.api_key, s.api_secret, s.rest_url)

def unwrap(x):
    """The client already unwraps `result` in most cases; tolerate both."""
    if isinstance(x, dict) and "result" in x:
        return x["result"]
    return x


raw = c._request("GET", f"/v2/products/{s.symbol}")
p = unwrap(raw)
for k in ("symbol", "contract_type", "contract_value", "tick_size",
          "taker_commission_rate", "maker_commission_rate",
          "position_size_limit", "max_leverage_notional",
          "default_leverage", "maintenance_margin", "initial_margin",
          "state", "trading_status"):
    print(f"  {k:24} {p.get(k)}")

print("\n  ui_config.show_bracket_orders :", (p.get("ui_config") or {}).get("show_bracket_orders"))
print("  product_specs                 :", p.get("product_specs"))

print("\n=== account ===")
bal = unwrap(c._request("GET", "/v2/wallet/balances", signed=True))
for row in bal or []:
    print(f"  {row['asset_symbol']:6} balance={row['balance']} available={row['available_balance']}")

print("\n=== open exposure ===")
for label, path in (("margined positions", "/v2/positions/margined"),
                    ("open orders", "/v2/orders")):
    try:
        rows = unwrap(c._request("GET", path, signed=True))
        print(f"  {label}: {len(rows) if rows else 0}")
    except DeltaError as exc:
        print(f"  {label}: error {exc}")
