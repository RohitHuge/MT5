"""Confirm GOLD.i# has a live market and check spread/stops from history."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5

if not mt5.initialize():
    raise SystemExit(f"init failed: {mt5.last_error()}")

ai = mt5.account_info()
print(f"account {ai.login} @ {ai.server}")
print(f"terminal time (local): {datetime.now()}")
print(f"utc now: {datetime.now(timezone.utc)}")

target = "GOLD.i#"
mt5.symbol_select(target, True)
time.sleep(3)  # let the quote arrive

s = mt5.symbol_info(target)
tick = mt5.symbol_info_tick(target)
print(f"\nsymbol_info_tick: bid={tick.bid} ask={tick.ask} time={tick.time} "
      f"({datetime.fromtimestamp(tick.time, timezone.utc):%Y-%m-%d %H:%M:%S} UTC)")

print(f"symbol_info.spread field = {s.spread}")

# Pull the last hour of ticks from the server to prove the market is live
end = datetime.now(timezone.utc)
start = end - timedelta(hours=6)
ticks = mt5.copy_ticks_range(target, start, end, mt5.COPY_TICKS_ALL)
print(f"\nticks in last 6h: {0 if ticks is None else len(ticks)}")

if ticks is not None and len(ticks):
    import numpy as np
    spread = np.array([t["ask"] - t["bid"] for t in ticks])
    px = np.array([t["bid"] for t in ticks])
    last = ticks[-1]
    print(f"  first {ticks[0]['time']}  last {last['time']}")
    print(f"  last bid/ask      {last['bid']:.2f} / {last['ask']:.2f}")
    print(f"  price range       {px.min():.2f} .. {px.max():.2f}")
    print(f"  spread  min/med/max = ${spread.min():.2f} / ${np.median(spread):.2f} / ${spread.max():.2f}")
    print(f"  spread  median in points = {np.median(spread)/s.point:.0f} pts")
    print()
    print("  >>> distance 10 (= $1.00) vs median spread:", end=" ")
    d = 10 * 10 * s.point
    print(f"${d:.2f} vs ${np.median(spread):.2f} -> "
          f"{'OK' if d > np.median(spread) else 'TOO TIGHT'}")

# also check the 24-7 variant
print("\n--- GOLD24-7.i# (24/7 variant) ---")
mt5.symbol_select("GOLD24-7.i#", True)
time.sleep(1)
s2 = mt5.symbol_info("GOLD24-7.i#")
t2 = mt5.symbol_info_tick("GOLD24-7.i#")
print(f"  bid={t2.bid} ask={t2.ask} point={s2.point} contract={s2.trade_contract_size}")
print(f"  volume {s2.volume_min}/{s2.volume_max} step {s2.volume_step}")

mt5.shutdown()
