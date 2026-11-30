"""Determine the funding-rate unit and sign from Delta's own data."""
from __future__ import annotations

import json
import time

from . import DeltaClient, load_settings

SYMBOLS = ["XAUTUSD", "PAXGUSD", "BTCUSD", "ETHUSD"]


def main() -> None:
    s = load_settings()
    c = DeltaClient(s.rest_url)

    print("=== raw funding fields ===")
    for sym in SYMBOLS:
        try:
            p = c.product(sym)
            t = c.ticker(sym)
        except Exception as exc:  # noqa: BLE001
            print(f"{sym}: {exc}")
            continue
        print(f"\n{sym}")
        print("  product.funding_rate     :", p.get("funding_rate"))
        print("  product.annualized_funding:", p.get("annualized_funding"))
        print("  ticker.funding_rate      :", t.get("funding_rate"))
        print("  ticker.annualized_funding:", t.get("annualized_funding"))
        print("  ticker.funding_method    :", t.get("funding_method"))

        rate = t.get("funding_rate")
        try:
            r = float(rate)
            print(f"  if fraction: {r * 3 * 365 * 100:.1f}% annualized")
            print(f"  if percent : {r / 100 * 3 * 365 * 100:.2f}% annualized")
        except (TypeError, ValueError):
            pass

    print("\n=== funding history (FUNDING:XAUTUSD) ===")
    now = int(time.time())
    try:
        rows = c.candles("FUNDING:XAUTUSD", "1h", now - 86400 * 3, now)
        print(f"rows: {len(rows)}")
        for r in rows[-6:]:
            print(" ", json.dumps(r))
    except Exception as exc:  # noqa: BLE001
        print("  unavailable:", exc)


if __name__ == "__main__":
    main()
