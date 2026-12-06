"""Discover the gold symbol name and spec on whatever account the local
terminal is currently logged into."""
from __future__ import annotations

import MetaTrader5 as mt5

if not mt5.initialize():
    raise SystemExit(f"init failed: {mt5.last_error()}")

ti = mt5.terminal_info()
ai = mt5.account_info()

print("=" * 62)
print("TERMINAL")
print("=" * 62)
print(f"  build       {ti.build}   connected {ti.connected}")
print(f"  data_path   {ti.data_path}")

print()
print("=" * 62)
print("ACCOUNT")
print("=" * 62)
if ai is None:
    print("  account_info() returned None -- not logged in")
else:
    print(f"  login       {ai.login}")
    print(f"  server      {ai.server}")
    print(f"  company     {ai.company}")
    print(f"  currency    {ai.currency}")
    print(f"  balance     {ai.balance}")
    print(f"  leverage    1:{ai.leverage}")
    mode = {0: "RETAIL_NETTING", 1: "EXCHANGE", 2: "RETAIL_HEDGING"}.get(
        ai.margin_mode, str(ai.margin_mode)
    )
    print(f"  margin_mode {mode}   <-- EA refuses to run on NETTING")

print()
print("=" * 62)
print("GOLD-LIKE SYMBOLS VISIBLE")
print("=" * 62)
total = mt5.symbols_total()
print(f"  symbols_total: {total}")
all_syms = mt5.symbols_get()
names = [s.name for s in all_syms] if all_syms else []

patterns = ("XAU", "GOLD", "XAG", "SILVER")
hits = sorted({n for n in names if any(p in n.upper() for p in patterns)})
print(f"  matches: {len(hits)}")
for h in hits:
    s = mt5.symbol_info(h)
    vis = "vis" if (s and s.visible) else "hid"
    sel = "sel" if (s and s.select) else "   "
    print(f"    {h:<22} {vis} {sel}")

print()
print("=" * 62)
print("SPEC: XAUUSD (if present)")
print("=" * 62)
for candidate in ("XAUUSD", "XAUUSD.", "XAUUSDm", "XAUUSD#", "XAUUSD_i"):
    s = mt5.symbol_info(candidate)
    if s is None:
        print(f"  {candidate:<12} NOT AVAILABLE")
    else:
        print(f"  {candidate:<12} EXISTS  point={s.point} digits={s.digits}")

print()
print("=" * 62)
print("SPEC DETAIL for every gold match")
print("=" * 62)
for h in hits:
    s = mt5.symbol_info(h)
    if s is None:
        continue
    spread = s.spread
    print(f"\n  --- {h} ---")
    print(f"    path            {s.path}")
    print(f"    description     {s.description}")
    print(f"    point           {s.point}")
    print(f"    digits          {s.digits}")
    print(f"    spread (pts)    {spread}")
    print(f"    trade_tick_size {s.trade_tick_size}")
    print(f"    trade_tick_value{s.trade_tick_value}")
    print(f"    contract_size   {s.trade_contract_size}")
    print(f"    volume_min/max  {s.volume_min} / {s.volume_max}  step {s.volume_step}")
    print(f"    trade_stops_lvl {s.trade_stops_level}")
    print(f"    trade_freeze    {s.trade_freeze_level}")
    print(f"    trade_mode      {s.trade_mode}")
    print(f"    filling_mode    {s.filling_mode}")
    print(f"    expiration_mode {s.expiration_mode}")
    print(f"    visible         {s.visible}")
    # 1 pip under the EA's convention (pip_points=10)
    print(f"    >> EA pip (10 x point) = {10 * s.point:.4f}")
    print(f"    >> EA distance 10 pips = {10 * 10 * s.point:.2f} price")
    print(f"    >> EA sl      10 pips = {10 * 10 * s.point:.2f} price")

mt5.shutdown()
