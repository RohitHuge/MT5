"""One-contract round trip on Delta TESTNET.

Purpose: prove the order path end to end before wiring the OCO engine.

    1. market BUY  1 contract
    2. attach stop_loss_order at entry - $2.00
    3. verify position + stop are registered on the exchange
    4. market SELL to close
    5. verify flat, no orders left

Exposure: ~$3.65 notional for a few seconds. TESTNET ONLY - refuses any other env.

    python scripts/delta_roundtrip.py --dry-run     # show the plan, send nothing
    python scripts/delta_roundtrip.py               # actually place
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, DeltaError
from experiments.delta.config import load_settings

SL_DISTANCE = 2.00      # dollars below entry


def unwrap(x):
    if isinstance(x, dict) and "result" in x:
        return x["result"]
    return x


def as_list(x):
    """Delta returns a bare dict for a single position and a list for many."""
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


def show_positions(c, pid: int):
    try:
        rows = as_list(c.positions(product_id=pid))
        if not rows:
            print("     positions: none")
            return []
        for r in rows:
            print(f"     position: size={r.get('size')} entry={r.get('entry_price')} "
                  f"liq={r.get('liquidation_price')} margin={r.get('margin')}")
        return rows
    except DeltaError as exc:
        print(f"     positions error: {exc}")
        return []


def show_orders(c, pid: int):
    try:
        rows = as_list(c.open_orders(product_id=pid))
        if not rows:
            print("     open orders: none")
            return []
        for r in rows:
            print(f"     order: id={r.get('id')} type={r.get('order_type')} "
                  f"side={r.get('side')} stop={r.get('stop_price')} "
                  f"size={r.get('size')} state={r.get('state')}")
        return rows
    except DeltaError as exc:
        print(f"     orders error: {exc}")
        return []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--size", type=int, default=1)
    args = ap.parse_args()

    s = load_settings()
    if s.env != "testnet":
        print(f"REFUSING: env is '{s.env}', this script only runs on testnet")
        return

    c = DeltaClient(s.api_key, s.api_secret, s.rest_url)
    prod = unwrap(c.product(s.symbol))
    pid = prod["id"]
    cv = float(prod["contract_value"])

    t = unwrap(c.ticker(s.symbol))
    q = t.get("quotes") or {}
    bid = float(q.get("best_bid") or t.get("close"))
    ask = float(q.get("best_ask") or t.get("close"))
    entry_est = ask
    sl = round(entry_est - SL_DISTANCE, 2)
    notional = args.size * cv * entry_est

    print(f"\n=== Delta round trip (TESTNET) ===")
    print(f"  symbol      {s.symbol} (product_id {pid})")
    print(f"  contract    {cv} XAUT/contract")
    print(f"  bid/ask     {bid:.2f} / {ask:.2f}  spread ${ask-bid:.2f}")
    print(f"  size        {args.size} contract  (~${notional:.2f} notional)")
    print(f"  planned SL  {sl:.2f}  ({SL_DISTANCE:.2f} below entry)")
    print(f"  worst case  ${args.size * cv * SL_DISTANCE:.4f}")

    if args.dry_run:
        print("\n  --dry-run: nothing sent")
        return

    state = {"bought": False, "position_open": False}

    try:
        # ---- 1. market BUY with bracket stop -------------------------
        print("\n[1] market BUY")
        order = {
            "product_id": pid,
            "size": args.size,
            "side": "buy",
            "order_type": "market_order",
            "bracket_stop_loss_price": str(sl),
        }
        try:
            r = unwrap(c.place_order(order))
            print(f"     placed: {r}")
            state["bought"] = True
        except DeltaError as exc:
            print(f"     bracket rejected: {exc}")
            print("     retrying without bracket (plain market)")
            order2 = {"product_id": pid, "size": args.size,
                      "side": "buy", "order_type": "market_order"}
            r = unwrap(c.place_order(order2))
            print(f"     placed: {r}")
            state["bought"] = True

        time.sleep(2)
        print("\n[2] state after entry")
        pos = show_positions(c, pid)
        show_orders(c, pid)
        state["position_open"] = bool(pos)
        if not pos:
            print("     !! no position appeared - aborting")
            return

        actual_entry = float(pos[0].get("entry_price") or entry_est)
        actual_sl = round(actual_entry - SL_DISTANCE, 2)
        print(f"     filled at {actual_entry:.2f}  (slippage ${actual_entry-ask:+.2f})")

        # ---- 2. ensure a stop exists --------------------------------
        orders = unwrap(c.open_orders(product_id=pid)) or []
        has_stop = any(o.get("order_type") in ("stop_loss_order", "bracket_order")
                       for o in orders)
        if not has_stop:
            print(f"\n[3] attaching standalone stop_loss_order @ {actual_sl:.2f}")
            stop = {
                "product_id": pid,
                "size": args.size,
                "side": "sell",
                "order_type": "stop_loss_order",
                "stop_price": str(actual_sl),
                "reduce_only": True,
            }
            try:
                r = unwrap(c.place_order(stop))
                print(f"     placed: {r}")
            except DeltaError as exc:
                print(f"     stop attach FAILED: {exc}")
        else:
            print("\n[3] stop already attached by the bracket")
        time.sleep(1)
        show_orders(c, pid)

        # ---- 3. close ------------------------------------------------
        print("\n[4] market SELL to close")
        close = {"product_id": pid, "size": args.size,
                 "side": "sell", "order_type": "market_order",
                 "reduce_only": True}
        try:
            r = unwrap(c.place_order(close))
            print(f"     placed: {r}")
        except DeltaError as exc:
            print(f"     close FAILED: {exc}")

        time.sleep(2)
        print("\n[5] final state")
        show_positions(c, pid)
        remaining = show_orders(c, pid)

        if remaining:
            print("\n     cancelling leftover orders (reduce_only safety net)")
            try:
                c.cancel_all(product_id=pid)
                print("     cancelled")
            except DeltaError as exc:
                print(f"     cancel_all failed: {exc}")

        print("\n[6] balances")
        for row in unwrap(c.balances()) or []:
            if row.get("asset_symbol") == "USD":
                print(f"     USD balance={row['balance']} available={row['available_balance']}")

        print("\n=== round trip complete ===")

    except Exception as exc:
        print(f"\n!! unhandled: {type(exc).__name__}: {exc}")
        if state["position_open"]:
            print("   attempting emergency close")
            try:
                c.place_order({"product_id": pid, "size": args.size, "side": "sell",
                               "order_type": "market_order", "reduce_only": True})
                print("   emergency close sent")
            except DeltaError as exc2:
                print(f"   emergency close FAILED: {exc2}")


if __name__ == "__main__":
    main()
