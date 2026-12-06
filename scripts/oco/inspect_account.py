"""Inspect whichever account the local terminal is now logged into, plus
list every saved account so we can see what changed."""
from __future__ import annotations

import MetaTrader5 as mt5

if not mt5.initialize():
    raise SystemExit(f"init failed: {mt5.last_error()}")

ai = mt5.account_info()
ti = mt5.terminal_info()

print("=" * 66)
print("ACTIVE ACCOUNT")
print("=" * 66)
if ai is None:
    print("  account_info() -> None (not logged in)")
else:
    mode = {0: "RETAIL_NETTING", 1: "EXCHANGE", 2: "RETAIL_HEDGING"}.get(
        ai.margin_mode, str(ai.margin_mode))
    print(f"  login        {ai.login}")
    print(f"  server       {ai.server}")
    print(f"  company      {ai.company}")
    print(f"  currency     {ai.currency}")
    print(f"  balance      {ai.balance}")
    print(f"  equity       {ai.equity}")
    print(f"  leverage     1:{ai.leverage}")
    print(f"  margin_mode  {mode}")
    print(f"  trade_allowed          {ai.trade_allowed}")
    print(f"  trade_expert_allowed   {ai.trade_expert}")

print()
print("=" * 66)
print("TERMINAL")
print("=" * 66)
print(f"  build {ti.build}   connected {ti.connected}   trade_allowed {ti.trade_allowed}")
print(f"  dlls_allowed {ti.dlls_allowed}")

print()
print("=" * 66)
print("GOLD SYMBOL ON THIS ACCOUNT")
print("=" * 66)
names = [s.name for s in (mt5.symbols_get() or [])]
gald = sorted(n for n in names
              if any(k in n.upper() for k in ("XAU", "GOLD")))
print(f"  matches: {gald}")

# find whichever one is actually a 100oz spot-gold CFD
best = None
for n in gald:
    s = mt5.symbol_info(n)
    if s and abs(s.trade_contract_size - 100.0) < 0.01 and s.trade_mode != 0:
        if "XAUCNH" in n or "XAUEUR" in n or "XAUJPY" in n:
            continue
        best = n
        break
print(f"  chosen: {best}")

if best:
    mt5.symbol_select(best, True)
    s = mt5.symbol_info(best)
    t = mt5.symbol_info_tick(best)
    print()
    print(f"  --- {best} ---")
    print(f"  point            {s.point}")
    print(f"  digits           {s.digits}")
    print(f"  contract_size    {s.trade_contract_size}")
    print(f"  tick_value       {s.trade_tick_value}")
    print(f"  spread (pts)     {s.spread}   (${s.spread * s.point:.2f})")
    print(f"  stops_level      {s.trade_stops_level} pts "
          f"(${s.trade_stops_level * s.point:.2f})")
    print(f"  volume min/max   {s.volume_min} / {s.volume_max}  step {s.volume_step}")
    print(f"  trade_mode       {s.trade_mode}   filling {s.filling_mode}")
    print(f"  bid / ask        {t.bid} / {t.ask}")
    print()
    pip = 10 * s.point
    print("  --- EA maths with pip_points=10 ---")
    print(f"  Pip()            ${pip:.2f}")
    print(f"  distance 10      ${10*pip:.2f}")
    print(f"  initial_sl 10    ${10*pip:.2f}  (price)  "
          f"= ${10*pip*100*s.trade_contract_size/100*0.05:.2f} at 0.05 lots")
    print(f"  trail 2          ${2*pip:.2f}")
    print(f"  spread vs trail  ${s.spread*s.point:.2f} vs ${2*pip:.2f}  "
          f"ratio {(2*pip)/(s.spread*s.point) if s.spread else 0:.2f}x")

mt5.shutdown()
