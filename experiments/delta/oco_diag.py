"""Diagnose why the OCO cycle count is what it is.

Breaks the 5-day window into: waiting for trigger, holding, cooldown, and
shows what actually limits the trade count.
"""
from __future__ import annotations

import statistics

from .client import DeltaClient, PROD_REST
from .data import CandleStore, clean_bars, to_bar
from .oco import OcoConfig, _ts, simulate_oco


def main() -> None:
    client = DeltaClient(base_url=PROD_REST)
    store = CandleStore(client, namespace="prod")
    start, end = _ts("2026-11-16"), _ts("2026-11-20", end_of_day=True)

    rows = store.get_or_fetch("XAUTUSD", "1m", start, end)
    bars = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])
    bars = clean_bars(bars, max_range_mult=8.0)

    p = client.product("XAUTUSD")
    cfg = OcoConfig(
        point=float(p["tick_size"]), pip_points=10.0,
        distance=100.0, initial_sl=80.0,
        trail_activation=20.0, trail_distance=30.0, trail_step=5.0,
        contracts=10000, contract_value=float(p["contract_value"]),
        taker_fee_rate=float(p["taker_commission_rate"]),
        funding_rate_pct_8h=0.005, max_holding_bars=240, cooldown_bars=5,
    )

    res = simulate_oco(bars, cfg)
    total_bars = len(bars)
    span_hours = total_bars / 60

    print(f"window          : {span_hours:.1f} hours ({total_bars} M1 bars)")
    print(f"cycles started  : {res.cycles}")
    print(f"  expired (no trigger): {res.expired}")
    print(f"  triggered     : {len(res.trades)}")

    held = [t.bars_held for t in res.trades]
    print(f"\nholding time (triggered trades)")
    print(f"  mean          : {statistics.mean(held):.1f} min")
    print(f"  median        : {statistics.median(held):.1f} min")
    print(f"  max           : {max(held)} min  (max_holding_bars={cfg.max_holding_bars})")
    print(f"  at max        : {sum(1 for h in held if h >= cfg.max_holding_bars)} trades")
    print(f"  total held    : {sum(held)} min ({sum(held) / total_bars * 100:.1f}% of window)")

    cooldown_min = (res.cycles - res.expired) * cfg.cooldown_bars
    print(f"\ntime accounting (% of {total_bars} bars)")
    print(f"  holding       : {sum(held)} ({sum(held) / total_bars * 100:.1f}%)")
    print(f"  cooldown      : {cooldown_min} ({cooldown_min / total_bars * 100:.1f}%)")
    waiting = total_bars - sum(held) - cooldown_min
    print(f"  waiting       : {waiting} ({waiting / total_bars * 100:.1f}%)")

    # Cost per cycle if we shortened holding
    print("\nwhat limits the count")
    avg_cycle = total_bars / res.cycles
    print(f"  avg cycle     : {avg_cycle:.1f} bars ({avg_cycle:.0f} min)")
    print(f"  -> max cycles at this holding: {int(total_bars / avg_cycle)}")
    print(f"  with max_holding=30 : ~{int(len(bars) / (statistics.mean(held) * 0.3 + 5 + 30))} cycles")
    print(f"  with max_holding=60 : ~{int(len(bars) / (statistics.mean(held) * 0.5 + 5 + 60))} cycles")

    # Trigger distance check
    print("\nwhy cycles expire")
    print(f"  distance      : {cfg.px(cfg.distance):.2f} price (100 pips)")
    # measure typical 60-bar excursion
    excursions = []
    for i in range(0, len(bars) - 60, 60):
        w = bars[i:i + 60]
        excursions.append(max(b["high"] for b in w) - w[0]["close"])
    med_exc = statistics.median(excursions)
    print(f"  median 60-bar up-move from a random point: {med_exc:.2f}")
    print(f"  -> a {cfg.px(cfg.distance):.2f} stop needs a move {cfg.px(cfg.distance) / med_exc:.1f}x that")


if __name__ == "__main__":
    main()
