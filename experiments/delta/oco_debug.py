"""Debug helper: inspect the largest OCO trades to validate the simulator."""
from __future__ import annotations

import sys

from .oco import OcoConfig, _ts, simulate_oco
from .client import DeltaClient
from .config import load_settings
from .data import CandleStore, clean_bars, to_bar


def main() -> None:
    s = load_settings()
    c = DeltaClient(s.rest_url)
    store = CandleStore(c)

    start = _ts("2026-11-16")
    end = _ts("2026-11-20", end_of_day=True)
    resolution = sys.argv[1] if len(sys.argv) > 1 else "1m"

    rows = store.get_or_fetch("XAUTUSD", resolution, start, end)
    bars = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])
    mult = float(sys.argv[2]) if len(sys.argv) > 2 else 8.0
    bars = clean_bars(bars, max_range_mult=mult, verbose=True)
    p = c.product("XAUTUSD")

    cfg = OcoConfig(
        point=float(p["tick_size"]),
        pip_points=10.0,
        distance=100.0,
        initial_sl=80.0,
        trail_activation=20.0,
        trail_distance=30.0,
        trail_step=5.0,
        contracts=8487,
        contract_value=float(p["contract_value"]),
        taker_fee_rate=float(p["taker_commission_rate"]),
        funding_rate_pct_8h=0.005,
        max_holding_bars=240,
        cooldown_bars=5,
    )

    res = simulate_oco(bars, cfg)
    print(f"bars={len(bars)} resolution={resolution} trades={len(res.trades)}")

    # sanity: verify each trade against bars
    idx = {b["ts"]: i for i, b in enumerate(bars)}
    max_pts = 0.0
    for t in res.trades:
        pts = abs(t.exit_price - t.entry) / cfg.point / cfg.pip_points
        max_pts = max(max_pts, pts)

    print(f"largest move in a trade: {max_pts:.1f} pips")
    print("\ntop 10 by net pnl:")
    print(f"{'dir':5} {'entry':>9} {'exit':>9} {'pips':>8} {'sl':>9} {'bars':>5} "
          f"{'gross':>10} {'net':>10} {'peak':>9}")
    for t in sorted(res.trades, key=lambda x: x.net_pnl, reverse=True)[:10]:
        pips = (t.exit_price - t.entry) * (1 if t.direction == "BUY" else -1) / cfg.pip
        print(f"{t.direction:5} {t.entry:>9.2f} {t.exit_price:>9.2f} {pips:>8.1f} "
              f"{t.current_sl:>9.2f} {t.bars_held:>5} {t.gross_pnl:>10.2f} "
              f"{t.net_pnl:>10.2f} {t.peak:>9.2f}")

    print("\nbottom 5 by net pnl:")
    for t in sorted(res.trades, key=lambda x: x.net_pnl)[:5]:
        pips = (t.exit_price - t.entry) * (1 if t.direction == "BUY" else -1) / cfg.pip
        print(f"{t.direction:5} {t.entry:>9.2f} {t.exit_price:>9.2f} {pips:>8.1f} "
              f"{t.current_sl:>9.2f} {t.bars_held:>5} {t.gross_pnl:>10.2f} "
              f"{t.net_pnl:>10.2f} {t.peak:>9.2f}")

    # Verify the biggest trade bar-by-bar
    if not res.trades:
        print("no trades")
        return
    big = max(res.trades, key=lambda x: x.net_pnl)
    i = idx.get(big.entry_ts, 0)
    print(f"\naudit biggest: {big.direction} entry={big.entry:.2f} (bar {i})")
    for k in range(i - 1, min(i + 6, len(bars))):
        b = bars[k]
        print(f"  bar {k}: O={b['open']:.2f} H={b['high']:.2f} L={b['low']:.2f} C={b['close']:.2f}")
    print(f"  exit={big.exit_price:.2f} sl={big.current_sl:.2f} peak={big.peak:.2f} "
          f"bars={big.bars_held}")


if __name__ == "__main__":
    main()
