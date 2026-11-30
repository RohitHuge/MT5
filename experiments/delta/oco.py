"""OCO dual-stop breakout + trailing SL simulator for Delta instruments.

Mirrors experts/oco/OcoStrategy.mqh:

  cycle start  : ref = previous bar close
                 buy_stop  = ref + distance
                 sell_stop = ref - distance
  trigger      : first side whose stop is touched wins; the other is dropped
  entry        : at the stop price
  initial SL   : entry +/- initial_sl
  trailing     : once profit >= trail_activation, SL ratchets behind the peak
                 by trail_distance, only moving in trade direction and only
                 when improving by at least trail_step
  exits        : SL hit, or max_holding_bars elapsed

Conservative intrabar rules (same as MQL5):
  * both stops crossed in one bar -> SELL assumed to have triggered first
  * on the trigger bar, the adverse extreme may hit the initial SL

Costs: Delta taker fee on entry and exit, plus perp funding while held.

    python -m delta.oco --from 2026-11-16 --to 2026-11-20 --lots 0.1 \
        --distance 100 --pip-points 10
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .client import DeltaClient, PROD_REST
from .config import load_settings
from .data import CandleStore, clean_bars, to_bar


@dataclass
class OcoConfig:
    # price increments
    point: float = 0.01              # tick size
    pip_points: float = 10.0         # points per "pip" (MT5 XAUUSD convention)
    distance: float = 100.0          # in pips
    initial_sl: float = 80.0         # in pips
    trail_activation: float = 20.0   # in pips
    trail_distance: float = 30.0     # in pips
    trail_step: float = 5.0          # in pips

    # sizing / costs
    contracts: int = 1
    contract_value: float = 0.001
    taker_fee_rate: float = 0.0001
    funding_rate_pct_8h: float = 0.005

    # cycle control
    max_holding_bars: int = 240
    cooldown_bars: int = 5
    pending_expiry_bars: int = 60

    @property
    def pip(self) -> float:
        return self.pip_points * self.point

    def px(self, pips: float) -> float:
        return pips * self.pip


@dataclass
class OcoTrade:
    direction: str
    entry_ts: int
    entry: float
    buy_stop: float
    sell_stop: float
    initial_sl: float
    current_sl: float
    exit_ts: int = 0
    exit_price: float = 0.0
    outcome: str = ""
    peak: float = 0.0
    gross_pnl: float = 0.0
    fees: float = 0.0
    funding: float = 0.0
    net_pnl: float = 0.0
    bars_held: int = 0
    trail_moved: bool = False
    notional: float = 0.0


@dataclass
class OcoResult:
    trades: list[OcoTrade] = field(default_factory=list)
    cycles: int = 0
    expired: int = 0


def simulate_oco(bars: list[dict], cfg: OcoConfig) -> OcoResult:
    res = OcoResult()
    if not bars:
        return res

    dist = cfg.px(cfg.distance)
    init_sl = cfg.px(cfg.initial_sl)
    activation = cfg.px(cfg.trail_activation)
    trail_dist = cfg.px(cfg.trail_distance)
    step = cfg.px(cfg.trail_step)

    i = 0
    n = len(bars)

    while i < n - 1:
        ref = bars[i]["close"]
        buy_stop = ref + dist
        sell_stop = ref - dist
        res.cycles += 1

        direction = ""
        entry = 0.0
        entry_i = -1

        # ── wait for a trigger ─────────────────────────────────────────
        limit = min(i + 1 + cfg.pending_expiry_bars, n)
        for j in range(i + 1, limit):
            bar = bars[j]
            buy_trig = bar["high"] >= buy_stop
            sell_trig = bar["low"] <= sell_stop

            if buy_trig and sell_trig:
                direction, entry, entry_i = "SELL", sell_stop, j   # conservative
                break
            if buy_trig:
                direction, entry, entry_i = "BUY", buy_stop, j
                break
            if sell_trig:
                direction, entry, entry_i = "SELL", sell_stop, j
                break

        if entry_i < 0:
            res.expired += 1
            i = limit           # skip the whole pending window
            continue

        is_buy = direction == "BUY"
        sl = entry - init_sl if is_buy else entry + init_sl
        peak = entry if is_buy else entry
        lowest = entry if not is_buy else 0.0

        trade = OcoTrade(
            direction=direction,
            entry_ts=bars[entry_i]["ts"],
            entry=entry,
            buy_stop=buy_stop,
            sell_stop=sell_stop,
            initial_sl=sl,
            current_sl=sl,
            peak=entry,
            notional=cfg.contracts * cfg.contract_value * entry,
        )

        entry_fee = trade.notional * cfg.taker_fee_rate
        exit_i = -1

        # ── manage the position ────────────────────────────────────────
        # Conservative ordering: the initial SL is live from the trigger bar.
        for k in range(entry_i, min(entry_i + 1 + cfg.max_holding_bars, n)):
            bar = bars[k]

            # 1) exit check against the CURRENT stop (before ratcheting)
            if is_buy and bar["low"] <= sl:
                exit_i, exit_price, outcome = k, sl, "SL"
                break
            if not is_buy and bar["high"] >= sl:
                exit_i, exit_price, outcome = k, sl, "SL"
                break

            # 2) survived -> update the extreme and ratchet
            if is_buy:
                if bar["high"] > peak:
                    peak = bar["high"]
                profit = peak - entry
                if profit >= activation:
                    cand = peak - trail_dist
                    if cand > sl + step:
                        sl = cand
                        trade.trail_moved = True
            else:
                low = bar["low"]
                if low < lowest:
                    lowest = low
                profit = entry - lowest
                if profit >= activation:
                    cand = lowest + trail_dist
                    if cand < sl - step:
                        sl = cand
                        trade.trail_moved = True

            trade.current_sl = sl
            trade.peak = peak if is_buy else lowest

        if exit_i < 0:
            last_i = min(entry_i + cfg.max_holding_bars, n - 1)
            exit_i = last_i
            exit_price = bars[last_i]["close"]
            outcome = "TIMEOUT"

        _close(trade, bars[exit_i]["ts"], exit_price, outcome,
               exit_i - entry_i, cfg, entry_fee)
        res.trades.append(trade)

        i = exit_i + 1 + cfg.cooldown_bars

    return res


def _close(trade, exit_ts, exit_price, outcome, bars_held, cfg: OcoConfig, entry_fee) -> None:
    sign = 1.0 if trade.direction == "BUY" else -1.0
    units = cfg.contracts * cfg.contract_value

    trade.exit_ts = exit_ts
    trade.exit_price = exit_price
    trade.outcome = outcome
    trade.bars_held = bars_held
    trade.current_sl = trade.current_sl
    trade.gross_pnl = (exit_price - trade.entry) * sign * units

    exit_notional = cfg.contracts * cfg.contract_value * exit_price
    trade.fees = entry_fee + exit_notional * cfg.taker_fee_rate

    funding = 0.0
    if cfg.funding_rate_pct_8h:
        periods = bars_held / (8 * 60)
        funding = trade.notional * (cfg.funding_rate_pct_8h / 100.0) * periods
    trade.funding = funding

    trade.net_pnl = trade.gross_pnl - trade.fees - funding


# ── reporting ────────────────────────────────────────────────────────────

def _ts(day: str, end_of_day: bool = False) -> int:
    dt = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    if end_of_day:
        dt += timedelta(days=1)
    return int(dt.timestamp())


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _stats(trades: list[OcoTrade]) -> dict:
    nets = [t.net_pnl for t in trades]
    wins = [p for p in nets if p > 0]
    losses = [p for p in nets if p < 0]
    eq = peak = dd = 0.0
    for p in nets:
        eq += p
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return {
        "n": len(nets),
        "wins": len(wins),
        "losses": len(losses),
        "wr": (len(wins) / len(nets) * 100) if nets else 0.0,
        "gross": sum(t.gross_pnl for t in trades),
        "fees": sum(t.fees for t in trades),
        "funding": sum(t.funding for t in trades),
        "net": sum(nets),
        "pf": (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else None,
        "dd": dd,
    }


def main() -> None:
    settings = load_settings()
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="start", default="2026-11-16")
    ap.add_argument("--to", dest="end", default="2026-11-20")
    ap.add_argument("--symbol", default="XAUTUSD")
    ap.add_argument("--resolution", default="1m")
    ap.add_argument("--lots", type=float, default=0.1, help="MT5-equivalent lots (XAUUSD: 1 lot = 100 oz)")
    ap.add_argument("--contracts", type=int, default=0, help="override: explicit contract count")
    ap.add_argument("--distance", type=float, default=100.0)
    ap.add_argument("--initial-sl", type=float, default=80.0)
    ap.add_argument("--trail-activation", type=float, default=20.0)
    ap.add_argument("--trail-distance", type=float, default=30.0)
    ap.add_argument("--trail-step", type=float, default=5.0)
    ap.add_argument("--pip-points", type=float, default=10.0)
    ap.add_argument("--max-holding-bars", type=int, default=240)
    ap.add_argument("--cooldown-bars", type=int, default=5)
    ap.add_argument("--no-filter", action="store_true",
                    help="keep outlier bars (not recommended: they fabricate profit)")
    ap.add_argument("--max-range-mult", type=float, default=8.0,
                    help="neutralise bars whose range exceeds N x the median range")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--feed", choices=["testnet", "prod"], default="prod",
                    help="candle source; testnet candles are corrupted, use prod")
    args = ap.parse_args()

    # Candles are public, so production data can be read without credentials.
    rest = PROD_REST if args.feed == "prod" else settings.rest_url
    client = DeltaClient(base_url=rest)
    store = CandleStore(client, namespace=args.feed)

    start = _ts(args.start)
    end = _ts(args.end, end_of_day=True)

    print(f"environment : {settings.env}   feed: {args.feed}")
    print(f"symbol      : {args.symbol}  ({args.resolution})")
    print(f"period      : {args.start} -> {args.end}")

    rows = store.get_or_fetch(args.symbol, args.resolution, start, end, refresh=args.refresh)
    if not rows:
        print("FAIL no candles")
        return
    bars = sorted((to_bar(r) for r in rows), key=lambda b: b["ts"])
    print(f"bars        : {len(bars):,}")
    print(f"gaps        : {sum(1 for a, b in zip(bars, bars[1:]) if b['ts'] - a['ts'] != 60)}")

    if not args.no_filter:
        bars = clean_bars(bars, max_range_mult=args.max_range_mult, verbose=True)

    product = client.product(args.symbol)
    contract_value = float(product.get("contract_value") or 0.001)
    fee = float(product.get("taker_commission_rate") or 0.0001)
    try:
        funding = float(client.ticker(args.symbol).get("funding_rate") or 0.0)
    except Exception:
        funding = 0.0

    # Sizing: MT5 XAUUSD 1 lot = 100 oz. Delta contract = contract_value XAUT.
    oz = args.lots * 100.0
    derived = int(round(oz / contract_value)) if contract_value > 0 else 0
    contracts = args.contracts or derived
    pos_limit = int(product.get("position_size_limit") or 0)
    max_notional = float(product.get("max_leverage_notional") or 0)
    price = bars[-1]["close"]
    notional = contracts * contract_value * price
    capped = ""
    if max_notional and notional > max_notional:
        allowed = int(max_notional / (contract_value * price))
        capped = f"  -> CAPPED to {allowed} contracts (max notional {max_notional:.0f})"
        contracts = allowed
        notional = contracts * contract_value * price
    elif pos_limit and contracts > pos_limit:
        capped = f"  -> CAPPED to {pos_limit} contracts (position limit)"
        contracts = pos_limit
        notional = contracts * contract_value * price

    print(f"\nsizing")
    print(f"  lots            : {args.lots}  (= {oz:.1f} oz)")
    print(f"  contracts       : {contracts}  (1 contract = {contract_value} XAUT){capped}")
    print(f"  notional        : ${notional:,.2f} at {price:.2f}")
    print(f"  fee             : {fee * 100:.3f}% taker")
    print(f"  funding         : {funding:.4f}%/8h")

    cfg = OcoConfig(
        point=float(product.get("tick_size") or 0.01),
        pip_points=args.pip_points,
        distance=args.distance,
        initial_sl=args.initial_sl,
        trail_activation=args.trail_activation,
        trail_distance=args.trail_distance,
        trail_step=args.trail_step,
        contracts=contracts,
        contract_value=contract_value,
        taker_fee_rate=fee,
        funding_rate_pct_8h=funding,
        max_holding_bars=args.max_holding_bars,
        cooldown_bars=args.cooldown_bars,
    )

    print(f"\nstrategy")
    print(f"  1 pip           : {cfg.pip:.4f} price ({int(cfg.pip_points)} points)")
    print(f"  stop distance   : {args.distance} pips = {cfg.px(args.distance):.2f} price")
    print(f"  initial SL      : {args.initial_sl} pips = {cfg.px(args.initial_sl):.2f}")
    print(f"  trail           : activate {args.trail_activation} / dist {args.trail_distance} / step {args.trail_step} pips")
    print(f"  risk per trade  : ${cfg.px(args.initial_sl) * contracts * contract_value:,.2f} (SL = initial)")
    print(f"  pip value       : ${cfg.pip * contracts * contract_value:,.2f}")

    res = simulate_oco(bars, cfg)
    print(f"\ncycles          : {res.cycles}  (expired without trigger: {res.expired})")
    print(f"trades          : {len(res.trades)}")

    if not res.trades:
        print("\nno trades")
        return

    hdr = (f"{'date':12} {'n':>3} {'W':>3} {'L':>3} {'win%':>6} {'gross':>10} "
           f"{'fees':>8} {'fund':>6} {'net':>10} {'PF':>5} {'DD':>9}")
    print("\ndaily breakdown")
    print(hdr)
    print("-" * len(hdr))

    by_day: dict[str, list[OcoTrade]] = {}
    for t in res.trades:
        by_day.setdefault(_day(t.exit_ts), []).append(t)

    tot = dict(n=0, wins=0, losses=0, gross=0.0, fees=0.0, funding=0.0, net=0.0)
    cursor = start
    while cursor < end:
        d = _day(cursor)
        st = _stats(by_day.get(d, []))
        pf = f"{st['pf']:.2f}" if st["pf"] else "  -  "
        print(f"{d:12} {st['n']:>3} {st['wins']:>3} {st['losses']:>3} {st['wr']:>5.1f}% "
              f"{st['gross']:>10.2f} {st['fees']:>8.2f} {st['funding']:>6.2f} "
              f"{st['net']:>10.2f} {pf:>5} {st['dd']:>9.2f}")
        for k in ("n", "wins", "losses", "gross", "fees", "funding", "net"):
            tot[k] += st[k]
        cursor += 86400

    print("-" * len(hdr))
    wr = (tot["wins"] / tot["n"] * 100) if tot["n"] else 0.0
    print(f"{'TOTAL':12} {tot['n']:>3} {tot['wins']:>3} {tot['losses']:>3} {wr:>5.1f}% "
          f"{tot['gross']:>10.2f} {tot['fees']:>8.2f} {tot['funding']:>6.2f} {tot['net']:>10.2f}")

    overall = _stats(res.trades)
    print("\noutcomes")
    counts: dict[str, int] = {}
    for t in res.trades:
        counts[t.outcome] = counts.get(t.outcome, 0) + 1
    print("  " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))

    trailed = [t for t in res.trades if t.trail_moved]
    print(f"  trail engaged   : {len(trailed)}/{len(res.trades)} trades")
    if trailed:
        moved = [t.current_sl - t.initial_sl for t in trailed if t.direction == "BUY"]
        moved += [t.initial_sl - t.current_sl for t in trailed if t.direction == "SELL"]
        if moved:
            print(f"  avg SL move     : {sum(moved) / len(moved):.2f} price")

    print(f"\nmax drawdown     : {overall['dd']:.2f}")
    print(f"net per trade    : {overall['net'] / max(1, overall['n']):+.3f}")
    print(f"fees as % of gross: {(tot['fees'] / abs(tot['gross']) * 100) if tot['gross'] else 0:.1f}%")
    print(f"return on notional: {overall['net'] / notional * 100:+.2f}%")


if __name__ == "__main__":
    main()
