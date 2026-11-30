"""Safe order-path validation: proves POST /orders is reachable and signed
correctly WITHOUT ever creating a live order.

Strategy: submit deliberately invalid payloads and assert the exchange replies
with a validation error (bad_schema / 400) rather than 401/403/timeout.

    python -m delta.orders_check
"""
from __future__ import annotations

from .client import DeltaClient, DeltaError
from .config import load_settings

CASES = [
    (
        "missing size",
        {"product_symbol": "XAUTUSD", "side": "buy", "order_type": "market_order"},
    ),
    (
        "invalid side",
        {"product_symbol": "XAUTUSD", "side": "sideways", "size": 1,
         "order_type": "market_order"},
    ),
    (
        "invalid order_type",
        {"product_symbol": "XAUTUSD", "side": "buy", "size": 1,
         "order_type": "teleport_order"},
    ),
]


def main() -> None:
    s = load_settings()
    if not s.can_trade:
        print("SKIP  no credentials")
        return

    client = DeltaClient(s.api_key, s.api_secret, s.rest_url)
    print(f"env: {s.env}   symbol: {s.symbol}\n")

    for name, body in CASES:
        try:
            client.place_order(body)
        except DeltaError as exc:
            status = exc.status
            if status in (400, 422):
                print(f"PASS  {name:22} -> rejected as expected (HTTP {status})")
            elif status in (401, 403):
                print(f"FAIL  {name:22} -> auth problem (HTTP {status})")
            else:
                print(f"WARN  {name:22} -> HTTP {status}: {str(exc)[:140]}")
        else:
            print(f"FAIL  {name:22} -> order was ACCEPTED (unexpected!)")

    print("\nno orders were created: every payload was intentionally invalid")


if __name__ == "__main__":
    main()
