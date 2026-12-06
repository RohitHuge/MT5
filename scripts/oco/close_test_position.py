"""URGENT: close the open test position on Skyriss, then report the fill."""
from __future__ import annotations

import time

import MetaTrader5 as mt5

SYM = "XAUUSD.c"

if not mt5.initialize():
    raise SystemExit(f"init failed: {mt5.last_error()}")

ai = mt5.account_info()
info = mt5.symbol_info(SYM)

print("=" * 66)
print("POSITIONS CURRENTLY OPEN")
print("=" * 66)
posed = mt5.positions_get()
if not posed:
    print("  none")
else:
    for p in posed:
        print(f"  ticket {p.ticket} {SYM} type={p.type} vol={p.volume} "
              f"open={p.price_open} cur={p.price_current} "
              f"sl={p.sl} tp={p.tp} profit={p.profit} magic={p.magic}")
        print(f"    SL attached: {'YES' if p.sl > 0 else 'NO'}   "
              f"TP attached: {'YES' if p.tp > 0 else 'NO'}")

print()
print("=" * 66)
print("CLOSING EVERYTHING WITH OUR MAGIC")
print("=" * 66)
my = mt5.positions_get(symbol=SYM) or []
if not my:
    print("  nothing to close")
for p in my:
    tick = mt5.symbol_info_tick(SYM)
    # closing a BUY = SELL at bid; closing a SELL = BUY at ask
    if p.type == 0:
        ctype, price = mt5.ORDER_TYPE_SELL, tick.bid
    else:
        ctype, price = mt5.ORDER_TYPE_BUY, tick.ask

    req = {
        "action":       mt5.TRADE_ACTION_DEAL,
        "symbol":       SYM,
        "volume":       p.volume,
        "type":         ctype,
        "position":     p.ticket,
        "price":        price,
        "deviation":    30,
        "magic":        918273,
        "comment":      "spec-test-close",
        "type_time":    mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_FOK,
    }
    t0 = time.perf_counter()
    r = mt5.order_send(req)
    el = (time.perf_counter() - t0) * 1000
    if r is None:
        print(f"  ticket {p.ticket}: close FAILED {mt5.last_error()}")
        continue
    ok = r.retcode == mt5.TRADE_RETCODE_DONE
    print(f"  ticket {p.ticket}: retcode {r.retcode} "
          f"{'DONE' if ok else 'FAILED'}  {r.comment!r}")
    print(f"    requested {price}  filled {r.price}  "
          f"slip {(r.price - price)/info.point:+.0f} pts  {el:.0f} ms")

time.sleep(1)
print()
print("=" * 66)
print("AFTER")
print("=" * 66)
ai2 = mt5.account_info()
print(f"  balance  {ai.balance} -> {ai2.balance}   "
      f"delta {ai2.balance - ai.balance:+.2f} {ai.currency}")
print(f"  open positions: {len(mt5.positions_get() or [])}")

# recent deals for the record
from datetime import datetime, timedelta, timezone
now = datetime.now(timezone.utc)
deals = mt5.history_deals_get(now - timedelta(hours=1), now + timedelta(hours=1))
if deals:
    print()
    print("  recent deals:")
    for d in deals:
        print(f"    #{d.ticket} {d.symbol} entry={d.entry} type={d.type} "
              f"vol={d.volume} price={d.price} profit={d.profit} "
              f"magic={d.magic} {d.comment!r}")

mt5.shutdown()
