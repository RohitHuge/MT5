"""Inspect instrument specs + funding conventions for gold products."""
from __future__ import annotations

from . import DeltaClient, load_settings

SYMBOLS = ["XAUTUSD", "PAXGUSD", "SILVERUSD"]


def main() -> None:
    s = load_settings()
    c = DeltaClient(s.api_key, s.api_secret, s.rest_url)

    for sym in SYMBOLS:
        try:
            p = c.product(sym)
            t = c.ticker(sym)
        except Exception as exc:  # noqa: BLE001
            print(f"{sym}: unavailable ({exc})")
            continue

        quotes = t.get("quotes") or {}
        bid = quotes.get("best_bid")
        ask = quotes.get("best_ask")
        spread = ""
        try:
            spread = f"{(float(ask) - float(bid)) / float(bid) * 10000:.2f} bps"
        except (TypeError, ValueError, ZeroDivisionError):
            spread = "n/a"

        print(f"\n=== {sym} (id {p.get('id')}) ===")
        print(f"  contract_value        : {p.get('contract_value')}")
        print(f"  tick_size             : {p.get('tick_size')}")
        print(f"  taker / maker fee     : {p.get('taker_commission_rate')} / {p.get('maker_commission_rate')}")
        print(f"  funding_method        : {p.get('funding_method')}")
        print(f"  funding_rate (ticker) : {t.get('funding_rate')}")
        print(f"  annualized_funding    : {t.get('annualized_funding')}")
        print(f"  last / bid / ask      : {t.get('close')} / {bid} / {ask}  ({spread})")
        print(f"  oi_value_usd          : {t.get('oi_value_usd')}")
        print(f"  volume 24h            : {t.get('volume')}")
        print(f"  max_leverage_notional : {p.get('max_leverage_notional')}")
        print(f"  position_size_limit   : {p.get('position_size_limit')}")


if __name__ == "__main__":
    main()
