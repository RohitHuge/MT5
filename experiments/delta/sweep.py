"""Parameter sweep for the Delta EMA+RSI strategy.

Runs a matrix of resolutions / RSI thresholds / stop widths / volatility gates
and reports the ranked results, using the corrected funding model.

    python -m delta.sweep --from 2026-11-16 --to 2026-11-20
"""
from __future__ import annotations

import argparse
import itertools
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .client import DeltaClient
from .config import load_settings
from .data import CandleStore, to_bar
from .sim import SimConfig, Trade, simulate
from .strategy.ema_rsi import detect_signals


@dataclass
class Combo:
    symbol: str
    resolution: str
    rsi_min_buy: float
    rsi_max_sell: float
    sl_swing_bars: int
    sl_buffer_points: float
    min_atr_points: float
    trades: list[Trade] = field(default_factory=list)
    error: str = ""

    @property
    def label(self) -> str:
        return (
            f"{self.symbol:8} {self.resolution:3} "
            f"rsi{int(self.rsi_min_buy)}/{int(self.rsi_max_sell)} "
            f"swing{self.sl_swing_bars} buf{int(self.sl_buffer_points)} "
            f"atr{int(self.min_atr_points)}"
        )


def _stats(trades: list[Trade]) -> dict:
    nets = [t.net_pnl for t in trades]
    wins = [p for p in nets if p > 0]
    losses = [p for p in nets if p < 0]
    equity = peak = dd = 0.0
    for p in nets:
        equity += p
        peak = max(peak, equity)
        dd = max(dd, peak - equity)
    return {
        "n": len(nets),
        "wins": len(wins),
        "wr": (len(wins) / len(nets) * 100) if nets else 0.0,
        "gross": sum(t.gross_pnl for t in trades),
        "fees": sum(t.fees for t in trades),
        "funding": sum(t.funding for t in trades),
        "net": sum(nets),
        "pf": (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else None,
        "dd": dd,
        "avg_win": (sum(wins) / len(wins)) if wins else 0.0,
        "avg_loss": (sum(losses) / len(losses)) if losses else 0.0,
    }


def _ts(day: str, end_of_day: bool = False) -> int:
    dt = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    if end_of_day:
        dt += timedelta(days=1)
    return int(dt.timestamp())


def main() -> None:
    settings = load_settings()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--from", dest="start", default="2026-11-16")
    ap.add_argument("--to", dest="end", default="2026-11-20")
    ap.add_argument("--risk", type=float, default=5.0)
    ap.add_argument("--rr", type=float, default=1.5)
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()

    client = DeltaClient(base_url=settings.rest_url)
    store = CandleStore(client)

    start = _ts(args.start)
    end = _ts(args.end, end_of_day=True)

    symbols = ["XAUTUSD", "PAXGUSD"]
    resolutions = ["1m", "5m", "15m"]
    rsi_sets = [(55.0, 45.0), (60.0, 40.0)]
    stop_sets = [(4, 15.0), (8, 30.0)]
    atr_sets = [0.0, 30.0]

    # Cache bars + product specs once per (symbol, resolution).
    bars_cache: dict[tuple[str, str], list[dict]] = {}
    spec_cache: dict[str, dict] = {}

    print(f"period : {args.start} -> {args.end}")
    print(f"grid   : {len(symbols)}x{len(resolutions)}x{len(rsi_sets)}x"
          f"{len(stop_sets)}x{len(atr_sets)} = "
          f"{len(symbols) * len(resolutions) * len(rsi_sets) * len(stop_sets) * len(atr_sets)} combos\n")

    print("fetching data...")
    for sym in symbols:
        try:
            spec_cache[sym] = client.product(sym)
        except Exception as exc:  # noqa: BLE001
            print(f"  {sym}: spec unavailable ({exc})")
            continue
        for res in resolutions:
            rows = store.get_or_fetch(sym, res, start, end, refresh=args.refresh)
            if not rows:
                print(f"  {sym} {res}: no data")
                continue
            bars = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])
            bars_cache[(sym, res)] = bars
            print(f"  {sym} {res}: {len(bars):,} bars")

    combos: list[Combo] = []
    for sym, res in itertools.product(symbols, resolutions):
        bars = bars_cache.get((sym, res))
        if not bars:
            continue
        product = spec_cache.get(sym) or {}
        point = float(product.get("tick_size") or 0.01)
        funding_pct = 0.0
        try:
            funding_pct = float(client.ticker(sym).get("funding_rate") or 0.0)
        except Exception:
            pass
        cfg = SimConfig(
            contract_value=float(product.get("contract_value") or 0.001),
            taker_fee_rate=float(product.get("taker_commission_rate") or 0.0001),
            funding_rate_pct_8h=funding_pct,
            risk_usd=args.risk,
            rr_target=args.rr,
            max_holding_bars=240 if res == "1m" else (96 if res == "5m" else 48),
        )
        for (rb, rs), (swing, buf), atr_pts in itertools.product(rsi_sets, stop_sets, atr_sets):
            combo = Combo(sym, res, rb, rs, swing, buf, atr_pts)
            try:
                signals = detect_signals(
                    bars, point=point, sl_swing_bars=swing, sl_buffer_points=buf,
                    rsi_min_buy=rb, rsi_max_sell=rs, rr_target=args.rr,
                    min_atr_points=atr_pts,
                )
                combo.trades = simulate(bars, signals, cfg)
            except Exception as exc:  # noqa: BLE001
                combo.error = str(exc)
            combos.append(combo)

    # ── full results ────────────────────────────────────────────────────
    print("\n" + "=" * 112)
    print("ALL RESULTS (sorted by net P&L)")
    print("=" * 112)
    header = (
        f"{'combo':44} {'n':>4} {'win%':>6} {'gross':>9} {'fees':>8} "
        f"{'fund':>7} {'net':>9} {'PF':>5} {'DD':>8}"
    )
    print(header)
    print("-" * len(header))

    scored = []
    for c in combos:
        st = _stats(c.trades)
        scored.append((st["net"], c, st))
    scored.sort(key=lambda x: x[0], reverse=True)

    for net, c, st in scored:
        pf = f"{st['pf']:.2f}" if st["pf"] else "  -  "
        print(
            f"{c.label:44} {st['n']:>4} {st['wr']:>5.1f}% {st['gross']:>9.2f} "
            f"{st['fees']:>8.2f} {st['funding']:>7.2f} {net:>9.2f} {pf:>5} {st['dd']:>8.2f}"
        )

    # ── best by profit factor with a minimum sample ─────────────────────
    print("\n" + "=" * 112)
    print("TOP 10 BY PROFIT FACTOR (>= 15 trades)")
    print("=" * 112)
    eligible = [(n, c, st) for n, c, st in scored if st["n"] >= 15 and st["pf"]]
    eligible.sort(key=lambda x: x[2]["pf"], reverse=True)
    print(header)
    print("-" * len(header))
    for net, c, st in eligible[:10]:
        print(
            f"{c.label:44} {st['n']:>4} {st['wr']:>5.1f}% {st['gross']:>9.2f} "
            f"{st['fees']:>8.2f} {st['funding']:>7.2f} {net:>9.2f} {st['pf']:>5.2f} {st['dd']:>8.2f}"
        )
    if not eligible:
        print("  (no combo reached 15 trades)")

    # ── effect summaries ────────────────────────────────────────────────
    def _avg(sel) -> dict:
        rows = [_stats(c.trades) for c in combos if sel(c)]
        if not rows:
            return {}
        return {
            "n": sum(r["n"] for r in rows) / len(rows),
            "net": sum(r["net"] for r in rows) / len(rows),
            "gross": sum(r["gross"] for r in rows) / len(rows),
            "fees": sum(r["fees"] for r in rows) / len(rows),
            "funding": sum(r["funding"] for r in rows) / len(rows),
            "wr": sum(r["wr"] for r in rows) / len(rows),
        }

    print("\n" + "=" * 112)
    print("ISOLATED EFFECTS (average across combos)")
    print("=" * 112)
    print(f"{'factor':34} {'trades':>8} {'win%':>7} {'gross':>9} {'fees':>8} {'fund':>7} {'net':>9}")
    print("-" * 88)

    for res in resolutions:
        a = _avg(lambda c, r=res: c.resolution == r)
        if a:
            print(f"{'resolution=' + res:34} {a['n']:>8.1f} {a['wr']:>6.1f}% "
                  f"{a['gross']:>9.2f} {a['fees']:>8.2f} {a['funding']:>7.2f} {a['net']:>9.2f}")

    for pair in rsi_sets:
        a = _avg(lambda c, p=pair: c.rsi_min_buy == p[0])
        if a:
            print(f"{'rsi=' + str(int(pair[0])) + '/' + str(int(pair[1])):34} "
                  f"{a['n']:>8.1f} {a['wr']:>6.1f}% {a['gross']:>9.2f} "
                  f"{a['fees']:>8.2f} {a['funding']:>7.2f} {a['net']:>9.2f}")

    for swing, buf in stop_sets:
        a = _avg(lambda c, s=swing: c.sl_swing_bars == s)
        if a:
            print(f"{'stop swing=' + str(swing) + ' buf' + str(int(buf)):34} "
                  f"{a['n']:>8.1f} {a['wr']:>6.1f}% {a['gross']:>9.2f} "
                  f"{a['fees']:>8.2f} {a['funding']:>7.2f} {a['net']:>9.2f}")

    for atr_pts in atr_sets:
        a = _avg(lambda c, v=atr_pts: c.min_atr_points == v)
        if a:
            label = "atr gate=off" if atr_pts == 0 else f"atr gate>={int(atr_pts)}pts"
            print(f"{label:34} {a['n']:>8.1f} {a['wr']:>6.1f}% {a['gross']:>9.2f} "
                  f"{a['fees']:>8.2f} {a['funding']:>7.2f} {a['net']:>9.2f}")

    for sym in symbols:
        a = _avg(lambda c, s=sym: c.symbol == s)
        if a:
            print(f"{'symbol=' + sym:34} {a['n']:>8.1f} {a['wr']:>6.1f}% "
                  f"{a['gross']:>9.2f} {a['fees']:>8.2f} {a['funding']:>7.2f} {a['net']:>9.2f}")


if __name__ == "__main__":
    main()
