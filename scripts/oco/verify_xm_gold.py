"""Confirm the exact gold symbol on XM and verify it is tradeable."""
from __future__ import annotations

import MetaTrader5 as mt5

if not mt5.initialize():
    raise SystemExit(f"init failed: {mt5.last_error()}")

ai = mt5.account_info()
print(f"account {ai.login} @ {ai.server}  balance {ai.balance} {ai.currency}")
print(f"margin_mode {ai.margin_mode} (2 = hedging)")
print()

# Does a bare 'GOLD' exist at all?
print("=== exact-name probes ===")
for name in ("GOLD", "GOLD.i#", "GOLD24-7.i#", "XAUUSD.i#", "XAUUSD", "GOLD.i", "GOLD#" ):
    s = mt5.symbol_info(name)
    print(f"  {name:<14} {'FOUND' if s else 'absent'}")

print()
print("=== full path listing of the metals group ===")
syms = mt5.symbols_get("Derivatives\\Spot Metals*")
if syms:
    for s in sorted(syms, key=lambda x: x.name):
        if any(k in s.name.upper() for k in ("XAU", "GOLD")):
            print(f"  {s.name:<18} path={s.path}")
else:
    print("  group query returned nothing")

print()
print("=== activate GOLD.i# and read live data ===")
target = "GOLD.i#"
if not mt5.symbol_select(target, True):
    print(f"  symbol_select('{target}') FAILED: {mt5.last_error()}")
else:
    print(f"  symbol_select('{target}') OK")
    s = mt5.symbol_info(target)
    print(f"  visible={s.visible} point={s.point} digits={s.digits}")
    print(f"  spread={s.spread} pts (${s.spread * s.point:.2f})")
    print(f"  stops_level={s.trade_stops_level} pts (${s.trade_stops_level * s.point:.2f})")
    print(f"  freeze_level={s.trade_freeze_level}")
    print(f"  volume min/max/step = {s.volume_min} / {s.volume_max} / {s.volume_step}")
    print(f"  trade_mode={s.trade_mode}  filling={s.filling_mode}")
    print(f"  trade_tick_value={s.trade_tick_value} contract={s.trade_contract_size}")

    tick = mt5.symbol_info_tick(target)
    if tick:
        spread = tick.ask - tick.bid
        print(f"  LIVE tick: bid={tick.bid} ask={tick.ask} spread=${spread:.2f} ({spread/s.point:.0f} pts)")

    # what the EA would compute
    pip = 10 * s.point          # pip_points = 10
    print()
    print("  --- EA maths with pip_points=10 ---")
    print(f"  Pip()                 = {pip:.4f}")
    print(f"  distance 10           = ${10 * pip:.2f}")
    print(f"  initial_sl 10         = ${10 * pip:.2f}")
    print(f"  trail_distance 55     = ${55 * pip:.2f}")
    print(f"  0.05 lots, $1.00 move = ${0.05 * s.trade_contract_size:.2f}")
    print(f"  min distance needed   = spread ${spread:.2f}  -> distance 10 = ${10*pip:.2f}  "
          f"{'OK' if 10*pip > spread else 'TOO TIGHT'}")

    # can we place a 1.00-distance stop? check stops level
    print()
    print(f"  stops_level ${s.trade_stops_level * s.point:.2f} vs distance ${10*pip:.2f}  "
          f"{'OK' if 10*pip > s.trade_stops_level*s.point else 'BLOCKED'}")

mt5.shutdown()
