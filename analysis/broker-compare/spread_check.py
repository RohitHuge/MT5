"""Compare live spread/execution quality: XM now vs Vantage's archived ticks."""
import MetaTrader5 as mt5
import numpy as np
from datetime import datetime, timedelta, timezone

mt5.initialize()

# --- XM current spread over recent history ---
s = mt5.symbol_info("GOLD.i#")
if s and not s.visible:
    mt5.symbol_select("GOLD.i#", True)

end = datetime.now(timezone.utc)
start = end - timedelta(hours=4)
t = mt5.copy_ticks_range("GOLD.i#", start, end, mt5.COPY_TICKS_ALL)

print("=" * 62)
print("XM  GOLD.i#   — spread over last 4h")
print("=" * 62)
if t is not None and len(t):
    sp = np.array([x["ask"] - x["bid"] for x in t])
    sp = sp[sp > 0]
    print(f"  ticks          {len(t):,}")
    print(f"  point          {s.point}")
    print(f"  spread  min    ${sp.min():.2f}  ({sp.min()/s.point:.0f} pts)")
    print(f"  spread  p25    ${np.percentile(sp,25):.2f}")
    print(f"  spread  median ${np.median(sp):.2f}  ({np.median(sp)/s.point:.0f} pts)")
    print(f"  spread  p90    ${np.percentile(sp,90):.2f}")
    print(f"  spread  max    ${sp.max():.2f}  ({sp.max()/s.point:.0f} pts)")
    print()
    print(f"  trail_distance = 2 pips = $0.20")
    print(f"  median spread  = ${np.median(sp):.2f}")
    ratio = 0.20 / np.median(sp)
    print(f"  trail / spread = {ratio:.2f}x   "
          f"{'>>> TRAIL IS INSIDE THE SPREAD' if ratio < 1 else 'ok'}")

mt5.shutdown()
