"""EMA-scalp backtest on production Delta candles, sized for a small account.

Answers: with a Rs 1,500 (~$17.50) account, what does this strategy actually earn
per day after fees and funding, and how long to grow it?

Runs read-only against public endpoints (no API keys needed).

    python scripts/delta_ema_backtest.py --days 30 --resolution 5m
    python scripts/delta_ema_backtest.py --days 30 --resolution 1m --risk-pct 1.0
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, PROD_REST          # noqa: E402
from experiments.delta.data import CandleStore, clean_bars, to_bar    # noqa: E402
from experiments.delta.sim import SimConfig, simulate                # noqa: E402
from experiments.delta.strategy.ema_rsi import detect_signals        # noqa: E402

INR_PER_USD = 85.7
CONTRACT_VALUE = 0.001

RES_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600}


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
    print(f"  fetched {before} bars, {len(bars)} after cleaning, "
          f"{datetime.fromtimestamp(bars[0]['ts'], tz=timezone.utc):%Y-%m-%d} -> "
          f"{datetime.fromtimestamp(bars[-1]['ts'], tz=timezone.utc):%Y-%m-%d}")
    return bars


def run(bars: list[dict], resolution: str, deposit_usd: float, risk_pct: float,
        rr: float, sl_swing: int, sl_buf: float, min_atr: float,
        rsi_buy: float, rsi_sell: float):
    point = 0.01
    signals = detect_signals(
        bars, point,
        sl_swing_bars=sl_swing,
        sl_buffer_points=sl_buf,
        rsi_min_buy=rsi_buy,
        rsi_max_sell=rsi_sell,
        min_atr_points=min_atr,
    )

    cfg = SimConfig(
        contract_value=CONTRACT_VALUE,
        taker_fee_rate=0.0001,
        funding_rate_pct_8h=0.005,
        risk_usd=max(deposit_usd * risk_pct / 100.0, 0.01),
        rr_target=rr,
        max_holding_bars=max(60, 1440 // max(1, RES_SECONDS[resolution] // 60)),
    )
    trades = simulate(bars, signals, cfg)
    return trades, cfg


def summarise(trades, bars, resolution: str, deposit_usd: float):
    if not trades:
        return {"n": 0}
    nets = [t.net_pnl for t in trades]
    wins = [p for p in nets if p > 0]
    losses = [p for p in nets if p <= 0]
    equity = peak = dd = 0.0
    for p in nets:
        equity += p
        peak = max(peak, equity)
        dd = max(dd, peak - equity)

    span_days = max(1.0, (bars[-1]["ts"] - bars[0]["ts"]) / 86400.0)

    # per-day buckets
    by_day: dict[str, float] = {}
    for t in trades:
        d = datetime.fromtimestamp(t.exit_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        by_day[d] = by_day.get(d, 0.0) + t.net_pnl
    day_vals = list(by_day.values())

    return {
        "n": len(nets),
        "wr": len(wins) / len(nets) * 100,
        "net": sum(nets),
        "pf": (sum(wins) / abs(sum(losses))) if losses and sum(losses) else None,
        "avg_win": (sum(wins) / len(wins)) if wins else 0.0,
        "avg_loss": (sum(losses) / len(losses)) if losses else 0.0,
        "fees": sum(t.fees for t in trades),
        "funding": sum(t.funding for t in trades),
        "dd": dd,
        "span_days": span_days,
        "per_day": sum(nets) / span_days,
        "days_traded": len(day_vals),
        "days_pos": sum(1 for v in day_vals if v > 0),
        "best_day": max(day_vals) if day_vals else 0.0,
        "worst_day": min(day_vals) if day_vals else 0.0,
        "max_notional": max((t.notional for t in trades), default=0.0),
        "max_leverage": max((t.notional / deposit_usd for t in trades), default=0.0),
    }


def projection(per_day_usd: float, deposit_usd: float, target_usd: float):
    """Days to reach target at a constant per-day rate (linear, not compounded)."""
    if per_day_usd <= 0:
        return None
    return max(0.0, (target_usd - deposit_usd) / per_day_usd)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="XAUTUSD")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--resolution", default="5m")
    ap.add_argument("--deposit-inr", type=float, default=1500)
    ap.add_argument("--risk-pct", type=float, default=1.0)
    ap.add_argument("--rr", type=float, default=1.5)
    ap.add_argument("--sl-swing", type=int, default=4)
    ap.add_argument("--sl-buffer", type=float, default=15)
    ap.add_argument("--min-atr", type=float, default=0)
    ap.add_argument("--rsi-buy", type=float, default=52)
    ap.add_argument("--rsi-sell", type=float, default=48)
    args = ap.parse_args()

    deposit_usd = args.deposit_inr / INR_PER_USD
    print(f"\n=== EMA scalp backtest ===")
    print(f"symbol={args.symbol} resolution={args.resolution} days={args.days}")
    print(f"deposit=Rs {args.deposit_inr:.0f} = ${deposit_usd:.2f}  |  risk {args.risk_pct}% = ${deposit_usd*args.risk_pct/100:.3f}/trade")

    bars = fetch(args.symbol, args.resolution, args.days)
    if len(bars) < 100:
        print("not enough bars")
        return

    trades, cfg = run(bars, args.resolution, deposit_usd, args.risk_pct, args.rr,
                      args.sl_swing, args.sl_buffer, args.min_atr,
                      args.rsi_buy, args.rsi_sell)
    s = summarise(trades, bars, args.resolution, deposit_usd)

    if s["n"] == 0:
        print("\nNo trades. The risk budget is too small for even 1 contract.")
        print(f"  contracts = risk_usd / (stop_distance * contract_value)")
        print(f"  with risk_usd=${cfg.risk_usd:.3f} a $5 stop needs contracts > 0 -> "
              f"needs stop < ${cfg.risk_usd/0.001:.1f}")
        return

    print(f"\n--- results ---")
    print(f"trades          {s['n']}")
    print(f"win rate        {s['wr']:.1f}%")
    print(f"net             ${s['net']:.4f}   (Rs {s['net']*INR_PER_USD:.2f})")
    print(f"profit factor   {s['pf']:.2f}" if s["pf"] else "profit factor   n/a")
    print(f"avg win/loss    ${s['avg_win']:.4f} / ${s['avg_loss']:.4f}")
    print(f"fees            ${s['fees']:.4f}")
    print(f"funding         ${s['funding']:.4f}")
    print(f"max drawdown    ${s['dd']:.4f}")
    print(f"span            {s['span_days']:.1f} days ({s['days_traded']} with trades, {s['days_pos']} profitable)")
    print(f"per day         ${s['per_day']:.4f}  (Rs {s['per_day']*INR_PER_USD:.2f})")
    print(f"best/worst day  ${s['best_day']:.4f} / ${s['worst_day']:.4f}")
    print(f"max notional    ${s['max_notional']:.2f}  (leverage {s['max_leverage']:.1f}x)")

    print(f"\n--- projection at this rate ---")
    for label, target_inr in (("recover Rs1500", 1500), ("grow to Rs8000", 8000)):
        d = projection(s["per_day"], deposit_usd, target_inr / INR_PER_USD)
        if d is None:
            print(f"{label:18} never (per-day rate is not positive)")
        else:
            print(f"{label:18} {d:.0f} days ({d/30:.1f} months)")


if __name__ == "__main__":
    main()
