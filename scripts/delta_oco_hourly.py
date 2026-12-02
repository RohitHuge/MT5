"""Step 1: which hours of the day does the OCO breakout actually work on Delta?

Runs the OCO simulator (mirrors experts/oco/OcoStrategy.mqh) over production
XAUTUSD candles, then buckets the closed trades by UTC hour of entry.

Read-only: public endpoints only, no API keys.

    python scripts/delta_oco_hourly.py --days 30 --resolution 1m
    python scripts/delta_oco_hourly.py --days 30 --distance 10 --sl 10 --trail 25
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, PROD_REST            # noqa: E402
from experiments.delta.data import CandleStore, clean_bars, to_bar      # noqa: E402
from experiments.delta.oco import OcoConfig, simulate_oco               # noqa: E402

INR = 85.7
PX = 3634.71          # only for sizing the notional; refreshed below
CONTRACT_VALUE = 0.001


def fetch(symbol: str, resolution: str, days: int) -> list[dict]:
    client = DeltaClient(PROD_REST)
    store = CandleStore(client, namespace="prod")
    end = int(datetime.now(tz=timezone.utc).timestamp())
    start = end - days * 86400
    rows = store.fetch(symbol, resolution, start, end)
    bars = [to_bar(r) for r in rows]
    bars.sort(key=lambda b: b["ts"])
    before = len(bars)
    bars = clean_bars(bars, max_range_mult=8.0)
    print(f"  {before} bars fetched, {len(bars)} after cleaning")
    print(f"  {datetime.fromtimestamp(bars[0]['ts'], tz=timezone.utc):%Y-%m-%d %H:%M} -> "
          f"{datetime.fromtimestamp(bars[-1]['ts'], tz=timezone.utc):%Y-%m-%d %H:%M} UTC")
    return bars


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="XAUTUSD")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--resolution", default="1m")
    ap.add_argument("--distance", type=float, default=10.0)   # pips
    ap.add_argument("--sl", type=float, default=10.0)         # pips
    ap.add_argument("--activation", type=float, default=5.0)
    ap.add_argument("--trail", type=float, default=25.0)
    ap.add_argument("--step", type=float, default=5.0)
    ap.add_argument("--contracts", type=int, default=38)      # ~8x on Rs1500
    ap.add_argument("--max-holding", type=int, default=240)
    ap.add_argument("--inr", type=float, default=1500.0)
    args = ap.parse_args()

    print(f"\n=== OCO hourly analysis: {args.symbol} {args.resolution} {args.days}d ===")
    print(f"geometry: distance={args.distance} sl={args.sl} "
          f"act={args.activation} trail={args.trail} step={args.step} (pips)")
    print(f"sizing  : {args.contracts} contracts | account Rs{args.inr:.0f}")

    bars = fetch(args.symbol, args.resolution, args.days)
    if len(bars) < 200:
        print("not enough bars")
        return

    price = bars[-1]["close"]
    notional = args.contracts * CONTRACT_VALUE * price
    leverage = notional / (args.inr / INR)
    print(f"  price {price:.2f} | notional ${notional:.2f} | leverage {leverage:.1f}x")
    if leverage > 10:
        print(f"  !! leverage {leverage:.1f}x exceeds the 8-10x safe band")

    cfg = OcoConfig(
        distance=args.distance, initial_sl=args.sl,
        trail_activation=args.activation, trail_distance=args.trail,
        trail_step=args.step, contracts=args.contracts,
        max_holding_bars=args.max_holding,
        cooldown_bars=1, pending_expiry_bars=1,
    )
    res = simulate_oco(bars, cfg)

    trades = [t for t in res.trades if t.exit_ts]
    if not trades:
        print("\nno closed trades")
        return

    span_days = max(1.0, (bars[-1]["ts"] - bars[0]["ts"]) / 86400.0)
    net_all = sum(t.net_pnl for t in trades)
    print(f"\n--- overall ---")
    print(f"cycles {res.cycles}  triggers {len(trades)}  expired {res.expired}")
    print(f"net ${net_all:.2f} (Rs {net_all*INR:.0f}) over {span_days:.0f} days "
          f"= Rs {net_all*INR/span_days:.1f}/day")
    wr = 100 * sum(1 for t in trades if t.net_pnl > 0) / len(trades)
    print(f"win rate {wr:.1f}%")

    # ── bucket by entry hour ───────────────────────────────────────────
    buckets: dict[int, list] = defaultdict(list)
    for t in trades:
        h = datetime.fromtimestamp(t.entry_ts, tz=timezone.utc).hour
        buckets[h].append(t)

    print(f"\n--- by UTC hour (IST = UTC+5:30) ---")
    hdr = f"{'UTC':>4} {'IST':>6} {'n':>4} {'win%':>6} {'net$':>9} {'Rs':>8} {'PF':>6}"
    print(hdr)
    print("-" * len(hdr))
    for h in range(24):
        ts = buckets.get(h)
        if not ts:
            continue
        nets = [t.net_pnl for t in ts]
        wins = [p for p in nets if p > 0]
        losses = [p for p in nets if p <= 0]
        pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) else float("inf")
        net = sum(nets)
        ist_min = (h * 60 + 330) % (24 * 60)
        ist = f"{ist_min//60:02d}:{ist_min%60:02d}"
        pfs = "  inf" if pf == float("inf") else f"{pf:6.2f}"
        print(f"{h:>4} {ist:>6} {len(ts):>4} {100*len(wins)/len(ts):>6.1f} "
              f"{net:>9.4f} {net*INR:>8.1f} {pfs}")

    # ── best contiguous windows ────────────────────────────────────────
    print(f"\n--- best 3-hour windows (by net) ---")
    rows = []
    for start_h in range(24):
        hours = [(start_h + k) % 24 for k in range(3)]
        sel = [t for h in hours for t in buckets.get(h, [])]
        if len(sel) < 5:
            continue
        net = sum(t.net_pnl for t in sel)
        wr2 = 100 * sum(1 for t in sel if t.net_pnl > 0) / len(sel)
        per_day = net * INR / span_days
        rows.append((per_day, start_h, hours, len(sel), wr2, net))
    rows.sort(reverse=True)
    for per_day, s, hours, n, wr2, net in rows[:8]:
        ist0 = ((hours[0] * 60 + 330) % 1440)
        ist1 = (((hours[-1] + 1) * 60 + 330) % 1440)
        print(f"UTC {hours[0]:02d}:00-{(hours[-1]+1)%24:02d}:00 "
              f"(IST {ist0//60:02d}:{ist0%60:02d}-{ist1//60:02d}:{ist1%60:02d}) "
              f"n={n:>4} win={wr2:>5.1f}% net=Rs{net*INR:>7.1f} -> Rs{per_day:>6.1f}/day")

    print(f"\n--- worst 3-hour windows ---")
    for per_day, s, hours, n, wr2, net in rows[-3:]:
        print(f"UTC {hours[0]:02d}:00-{(hours[-1]+1)%24:02d}:00 n={n:>4} "
              f"win={wr2:>5.1f}% net=Rs{net*INR:>7.1f} -> Rs{per_day:>6.1f}/day")


if __name__ == "__main__":
    main()
