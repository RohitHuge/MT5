"""Is this account demo or live? Is the market open? What is the real spread?"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5
import numpy as np

if not mt5.initialize():
    raise SystemExit(f"init failed: {mt5.last_error()}")

ai = mt5.account_info()
ti = mt5.terminal_info()

print("=" * 62)
print("ACCOUNT TYPE  (this decides whether a test order is safe)")
print("=" * 62)
trade_mode = {0: "DEMO", 1: "CONTEST", 2: "REAL"}.get(ai.trade_mode, ai.trade_mode)
print(f"  login        {ai.login}")
print(f"  server       {ai.server}")
print(f"  company      {ai.company}")
print(f"  trade_mode   {trade_mode}   <-- 0=demo 2=REAL")
print(f"  currency     {ai.currency}")
print(f"  balance      {ai.balance}")
print(f"  credit       {ai.credit}")
print(f"  trade_allowed          {ai.trade_allowed}")
print(f"  trade_expert_allowed   {ai.trade_expert}")
print(f"  terminal trade_allowed {ti.trade_allowed}")
print(f"  terminal dlls_allowed  {ti.dlls_allowed}")

SYM = "XAUUSD.c"
mt5.symbol_select(SYM, True)
s = mt5.symbol_info(SYM)

print()
print("=" * 62)
print("MARKET OPEN?")
print("=" * 62)
now = datetime.now(timezone.utc)
print(f"  utc now      {now:%Y-%m-%d %H:%M:%S}  (weekday {now:%A})")

# pull recent ticks - proof of life
for hours in (1, 6, 24):
    t = mt5.copy_ticks_range(SYM, now - timedelta(hours=hours), now,
                             mt5.COPY_TICKS_ALL)
    n = 0 if t is None else len(t)
    print(f"  ticks last {hours:>2}h  {n:,}")

tick = mt5.symbol_info_tick(SYM)
print(f"  symbol_info_tick  bid={tick.bid} ask={tick.ask}")
if tick.time:
    age = now.timestamp() - tick.time
    print(f"  last tick age     {age:.0f}s  "
          f"({'STALE - market closed' if age > 300 else 'live'})")

print()
print("=" * 62)
print("REAL SPREAD (from ticks)")
print("=" * 62)
t = mt5.copy_ticks_range(SYM, now - timedelta(hours=24), now, mt5.COPY_TICKS_ALL)
if t is not None and len(t):
    sp = np.array([x["ask"] - x["bid"] for x in t])
    sp = sp[sp > 0]
    if len(sp):
        print(f"  samples      {len(sp):,}")
        print(f"  min          ${sp.min():.2f}  ({sp.min()/s.point:.0f} pts)")
        print(f"  median       ${np.median(sp):.2f}  ({np.median(sp)/s.point:.0f} pts)")
        print(f"  p90          ${np.percentile(sp,90):.2f}")
        print(f"  max          ${sp.max():.2f}")
        px = np.array([x["bid"] for x in t if x["bid"] > 0])
        if len(px):
            print(f"  price range  {px.min():.2f} .. {px.max():.2f}")
        print()
        print(f"  trail 2 pips = $0.20")
        print(f"  median spread= ${np.median(sp):.2f}")
        r = 0.20 / np.median(sp) if np.median(sp) else 0
        print(f"  trail/spread = {r:.2f}x   "
              f"{'INSIDE SPREAD' if r < 1 else 'ok'}")
else:
    print("  no ticks available -> market closed or no history")

mt5.shutdown()
