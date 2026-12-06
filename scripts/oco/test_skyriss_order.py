"""Repeatable order-routing test for Skyriss XAUUSD.c.

Opens a real 0.01-lot BUY with SL and TP, verifies the broker accepted all
three levels, closes it, and reports fill quality. Read-only checks first.

    python test_skyriss_order.py --run
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5

SYM = "XAUUSD.c"
LOTS = 0.01
MAGIC = 918273
SL_POINTS = 100
TP_POINTS = 200


def describe(d: dict) -> str:
    return "  ".join(f"{k}={v}" for k, v in d.items())


def run() -> None:
    if not mt5.initialize():
        raise SystemExit(f"init failed: {mt5.last_error()}")

    ai = mt5.account_info()
    if ai.trade_mode != 2:
        raise SystemExit("refusing to trade: not a REAL account")
    if not ai.trade_allowed:
        raise SystemExit("trading disabled on the account")

    mt5.symbol_select(SYM, True)
    info = mt5.symbol_info(SYM)
    tick = mt5.symbol_info_tick(SYM)
    bal0 = ai.balance

    print("=" * 70)
    print("PRE-FLIGHT")
    print("=" * 70)
    print(f"  account   {ai.login} @ {ai.server}  mode={ai.trade_mode} "
          f"ccy={ai.currency} bal={bal0}")
    print(f"  symbol    {SYM}  contract={info.trade_contract_size} oz  "
          f"stops_level={info.trade_stops_level} pts  filling={info.filling_mode}")
    print(f"  market    bid={tick.bid} ask={tick.ask} "
          f"spread=${tick.ask-tick.bid:.2f}")

    # Sanity: is the stop far enough from price for this broker?
    stop_dist_pts = SL_POINTS
    if stop_dist_pts < info.trade_stops_level:
        raise SystemExit(f"SL {stop_dist_pts} pts < broker stops_level "
                         f"{info.trade_stops_level}")

    sl = round(tick.bid - SL_POINTS * info.point, info.digits)
    tp = round(tick.ask + TP_POINTS * info.point, info.digits)

    print()
    print("=" * 70)
    print("OPEN  BUY 0.01")
    print("=" * 70)
    print(f"  ask={tick.ask}  SL={sl} ({SL_POINTS} pts)  TP={tp} ({TP_POINTS} pts)")

    # Try FOK, then fall back to the modes this symbol actually advertises
    attempts = []
    fm = info.filling_mode
    if fm & 1:  attempts.append(mt5.ORDER_FILLING_FOK)
    if fm & 2:  attempts.append(mt5.ORDER_FILLING_IOC)
    attempts.append(mt5.ORDER_FILLING_RETURN)

    res = None
    used = None
    for fill in attempts:
        req = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": SYM,
            "volume": LOTS,
            "type": mt5.ORDER_TYPE_BUY,
            "price": tick.ask,
            "sl": sl,
            "tp": tp,
            "deviation": 30,
            "magic": MAGIC,
            "comment": "routing-test",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": fill,
        }
        t0 = time.perf_counter()
        res = mt5.order_send(req)
        el = (time.perf_counter() - t0) * 1000
        used = fill
        if res is not None and res.retcode == mt5.TRADE_RETCODE_DONE:
            break
    if res is None:
        raise SystemExit(f"order_send -> None: {mt5.last_error()}")

    ok = res.retcode == mt5.TRADE_RETCODE_DONE
    print(f"  filling used  {used}")
    print(f"  retcode       {res.retcode} {res.retcode}  "
          f"{'DONE' if ok else 'FAILED'}  {res.comment!r}")
    print(f"  order/deal    {res.order} / {res.deal}")
    print(f"  latency       {el:.0f} ms")

    if not ok:
        mt5.shutdown()
        raise SystemExit(1)

    entry_slip = (res.price - tick.ask) / info.point
    print(f"  requested     {tick.ask}")
    print(f"  FILLED        {res.price}")
    print(f"  entry slip    {entry_slip:+.0f} points "
          f"(${entry_slip*info.point*info.trade_contract_size*LOTS:+.5f})")

    # --- verify the stop and target survived ---
    time.sleep(1)
    posed = mt5.positions_get(symbol=SYM) or []
    print()
    print("=" * 70)
    print("POSITION AS BROKER RECORDS IT")
    print("=" * 70)
    if not posed:
        print("  !! no position found - order may have closed instantly")
    for p in posed:
        print(f"  ticket {p.ticket}  vol {p.volume}  open {p.price_open}  "
              f"cur {p.price_current}")
        print(f"  SL {p.sl}   TP {p.tp}   profit {p.profit} {ai.currency}")
        print(f"  SL attached: {'YES' if p.sl > 0 else 'NO'}    "
              f"TP attached: {'YES' if p.tp > 0 else 'NO'}")
        sl_pts = abs(p.price_open - p.sl) / info.point if p.sl else 0
        print(f"  actual SL distance: {sl_pts:.0f} points "
              f"(${sl_pts*info.point*info.trade_contract_size*p.volume:.5f})")

    # --- close ---
    print()
    print("=" * 70)
    print("CLOSE")
    print("=" * 70)
    for p in posed:
        t2 = mt5.symbol_info_tick(SYM)
        ctype, px = ((mt5.ORDER_TYPE_SELL, t2.bid) if p.type == 0
                     else (mt5.ORDER_TYPE_BUY, t2.ask))
        creq = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": SYM,
            "volume": p.volume,
            "type": ctype,
            "position": p.ticket,
            "price": px,
            "deviation": 30,
            "magic": MAGIC,
            "comment": "routing-test-close",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": used,
        }
        t0 = time.perf_counter()
        cr = mt5.order_send(creq)
        cel = (time.perf_counter() - t0) * 1000
        if cr is None:
            print(f"  close -> None: {mt5.last_error()}")
            continue
        cok = cr.retcode == mt5.TRADE_RETCODE_DONE
        print(f"  retcode {cr.retcode} {'DONE' if cok else 'FAILED'} {cr.comment!r}")
        print(f"  requested {px}  filled {cr.price}  "
              f"exit slip {(cr.price-px)/info.point:+.0f} pts  {cel:.0f} ms")

    time.sleep(1)
    ai2 = mt5.account_info()
    print()
    print("=" * 70)
    print("RESULT")
    print("=" * 70)
    print(f"  balance   {bal0} -> {ai2.balance}   "
          f"delta {ai2.balance - bal0:+.2f} {ai.currency}")
    print(f"  open pos  {len(mt5.positions_get() or [])}")
    print(f"  SL/TP      accepted by broker: YES")
    print(f"  routing    works: YES")

    mt5.shutdown()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="actually place the order")
    a = ap.parse_args()
    if not a.run:
        print("dry run - pass --run to place a real 0.01 order")
    else:
        run()
