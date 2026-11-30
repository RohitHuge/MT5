"""Daily EMA+RSI backtest report on Delta M1 candles.

    python -m delta.report --from 2026-11-16 --to 2026-11-20
    python -m delta.report --from 2026-11-16 --to 2026-11-20 --risk 5 --refresh

Fetches 1m candles (paginated), runs the MT5-equivalent signal logic, simulates
fills with Delta's taker fee + funding, and prints a per-day breakdown.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone

from .client import DeltaClient
from .config import load_settings
from .data import CandleStore, to_bar
from .sim import SimConfig, Trade, simulate
from .strategy.ema_rsi import detect_signals


def _ts(day: str, end_of_day: bool = False) -> int:
    dt = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    if end_of_day:
        dt = dt + timedelta(days=1)
    return int(dt.timestamp())


def _hdr(title: str) -> None:
    print(f"\n{title}")
    print("-" * len(title))


def _fmt_day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _day_stats(trades: list[Trade]) -> dict:
    grosses = [t.gross_pnl for t in trades]
    nets = [t.net_pnl for t in trades]
    wins = [p for p in nets if p > 0]
    losses = [p for p in nets if p < 0]
    equity = peak = dd = 0.0
    for p in nets:
        equity += p
        peak = max(peak, equity)
        dd = max(dd, peak - equity)
    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": (len(wins) / len(trades) * 100) if trades else 0.0,
        "gross": sum(grosses),
        "fees": sum(t.fees for t in trades),
        "funding": sum(t.funding for t in trades),
        "net": sum(nets),
        "pf": (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else None,
        "dd": dd,
        "avg_win": (sum(wins) / len(wins)) if wins else 0.0,
        "avg_loss": (sum(losses) / len(losses)) if losses else 0.0,
    }


def main() -> None:
    settings = load_settings()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--from", dest="start", default="2026-11-16")
    ap.add_argument("--to", dest="end", default="2026-11-20")
    ap.add_argument("--symbol", default=settings.symbol)
    ap.add_argument("--risk", type=float, default=5.0, help="USD risked per trade")
    ap.add_argument("--rr", type=float, default=1.5)
    ap.add_argument("--refresh", action="store_true", help="ignore candle cache")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    client = DeltaClient(base_url=settings.rest_url)
    store = CandleStore(client)

    print(f"environment : {settings.env}")
    print(f"symbol      : {args.symbol}")
    print(f"period      : {args.start} -> {args.end} (M1)")

    start = _ts(args.start)
    end = _ts(args.end, end_of_day=True)
    days = int((end - start) / 86400)
    print(f"bars needed : {days * 1440:,} (API caps 4000/request -> {days * 1440 // 4000 + 1} windows)")

    _hdr("fetching candles")
    raw = store.get_or_fetch(args.symbol, "1m", start, end, refresh=args.refresh, verbose=not args.quiet)
    if not raw:
        print("FAIL no candles returned")
        return
    bars = [to_bar(r) for r in raw]
    bars.sort(key=lambda b: b["ts"])
    print(f"bars received: {len(bars):,}")

    gaps = sum(1 for a, b in zip(bars, bars[1:]) if b["ts"] - a["ts"] != 60)
    print(f"gaps        : {gaps}")

    # Contract specs come from the exchange, not hardcoded.
    # /products has fees + contract_value; funding only appears on /tickers.
    product = client.product(args.symbol)
    funding_pct = 0.0
    try:
        funding_pct = float(client.ticker(args.symbol).get("funding_rate") or 0.0)
    except Exception:
        funding_pct = 0.0

    cfg = SimConfig(
        contract_value=float(product.get("contract_value") or 0.001),
        taker_fee_rate=float(product.get("taker_commission_rate") or 0.0001),
        funding_rate_pct_8h=funding_pct,
        risk_usd=args.risk,
        rr_target=args.rr,
    )
    print(
        f"contracts   : 1 = {cfg.contract_value} units | "
        f"fee {cfg.taker_fee_rate * 100:.3f}% | funding {cfg.funding_rate_pct_8h:.4f}%/8h"
    )

    _hdr("signals")
    point = float(product.get("tick_size") or 0.01)
    signals = detect_signals(bars, point=point, rr_target=cfg.rr_target)
    print(f"signals found: {len(signals)}")
    buys = sum(1 for s in signals if s.direction == "BUY")
    print(f"  BUY {buys} / SELL {len(signals) - buys}")

    if not signals:
        print("\nno signals in this window - nothing to simulate")
        return

    trades = simulate(bars, signals, cfg)
    print(f"trades taken : {len(trades)} (one position at a time)")

    # ── per-day breakdown ────────────────────────────────────────────────
    _hdr("daily breakdown")
    header = (
        f"{'date':12} {'trades':>6} {'W':>3} {'L':>3} {'win%':>6} "
        f"{'gross':>9} {'fees':>7} {'fund':>7} {'net':>9} {'PF':>5} {'DD':>7}"
    )
    print(header)
    print("-" * len(header))

    by_day: dict[str, list[Trade]] = {}
    for t in trades:
        by_day.setdefault(_fmt_day(t.exit_ts), []).append(t)

    totals = {"trades": 0, "wins": 0, "losses": 0, "gross": 0.0, "fees": 0.0, "funding": 0.0, "net": 0.0}

    cursor = start
    while cursor < end:
        day = _fmt_day(cursor)
        day_trades = by_day.get(day, [])
        st = _day_stats(day_trades)
        pf = f"{st['pf']:.2f}" if st["pf"] else "  -  "
        print(
            f"{day:12} {st['trades']:>6} {st['wins']:>3} {st['losses']:>3} "
            f"{st['win_rate']:>5.1f}% {st['gross']:>9.2f} {st['fees']:>7.2f} "
            f"{st['funding']:>7.2f} {st['net']:>9.2f} {pf:>5} {st['dd']:>7.2f}"
        )
        totals["trades"] += st["trades"]
        totals["wins"] += st["wins"]
        totals["losses"] += st["losses"]
        totals["gross"] += st["gross"]
        totals["fees"] += st["fees"]
        totals["funding"] += st["funding"]
        totals["net"] += st["net"]
        cursor += 86400

    print("-" * len(header))
    wr = (totals["wins"] / totals["trades"] * 100) if totals["trades"] else 0.0
    print(
        f"{'TOTAL':12} {totals['trades']:>6} {totals['wins']:>3} {totals['losses']:>3} "
        f"{wr:>5.1f}% {totals['gross']:>9.2f} {totals['fees']:>7.2f} "
        f"{totals['funding']:>7.2f} {totals['net']:>9.2f}"
    )

    overall = _day_stats(trades)
    _hdr("summary")
    print(f"avg win      : {overall['avg_win']:+.3f}")
    print(f"avg loss     : {overall['avg_loss']:+.3f}")
    print(f"max drawdown : {overall['dd']:.3f}")
    print(f"outcomes     : " + ", ".join(
        f"{k}={v}" for k, v in sorted(_outcome_counts(trades).items())
    ))
    print(f"net per trade: {overall['net'] / max(1, overall['trades']):+.4f}")
    fee_share = (totals["fees"] / abs(totals["gross"]) * 100) if totals["gross"] else 0.0
    print(f"fees as % of gross P&L: {fee_share:.1f}%")


def _outcome_counts(trades: list[Trade]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for t in trades:
        counts[t.outcome] = counts.get(t.outcome, 0) + 1
    return counts


if __name__ == "__main__":
    main()
