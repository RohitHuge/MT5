"""Verify Delta testnet credentials end to end using the project's own client."""
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, DeltaError, TESTNET_REST, PROD_REST
from experiments.delta.config import load_settings

s = load_settings()
print(f"env        : {s.env}")
print(f"rest_url   : {s.rest_url}")
print(f"key len    : {len(s.api_key)}   secret len: {len(s.api_secret)}")
print(f"can_trade  : {s.can_trade}\n")

client = DeltaClient(s.api_key, s.api_secret, s.rest_url)

def show(label, fn):
    try:
        v = fn()
        print(f"  {label:22} OK   {str(v)[:220]}")
        return v
    except DeltaError as exc:
        print(f"  {label:22} FAIL {exc}")
    except Exception as exc:
        print(f"  {label:22} FAIL {type(exc).__name__}: {exc}")
    return None


# avoid probing endpoints that need an optional helper
def balances():
    return client._request("GET", "/v2/wallet/balances", signed=True)


def profile():
    return client._request("GET", "/v2/profile", signed=True)


def fill_history():
    return client._request("GET", "/v2/fills", signed=True)


print("=== signed (authenticated) calls ===")
show("wallet/balances", balances)
show("profile", profile)
show("fills", fill_history)

print("\n=== public sanity ===")
show("ticker XAUTUSD", lambda: client.ticker("XAUTUSD"))
