"""Tick-level OCO breakout backtest for Delta Exchange XAUTUSD.

Simulates the same strategy as the live MT5 OCO engine:
  - On each M1 bar close: arm buy-stop at mid+distance, sell-stop at mid-distance
  - Entry: tick crosses stop level (market fill assumed at stop price)
  - Trailing SL: arms after trail_activation_pips, ratchets in trail_step_pips
  - Max loss: initial_sl_pips from entry
  - Fees: Delta taker fee $0.00038706 per contract per side

Usage:
    python scripts/delta_oco_backtest.py
    python scripts/delta_oco_backtest.py --contracts 1000 --distance 20 --sl 20
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import timezone
from pathlib import Path
from typing import Optional

import pandas as pd
import numpy as np

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

TICKS_DIR = Path(__file__).resolve().parents[1] / "analysis" / "delta_ticks"
TAKER_FEE  = 0.00038706   # USD per contract per side
CONTRACT_OZ = 0.001        # 1 contract = 0.001 XAUT (troy oz)
PIP         = 0.10         # 1 pip = $0.10 on XAUUSD/XAUTUSD


@dataclass
class BtConfig:
    contracts: int   = 1000
    midpoint_bars: int = 20      # M1 bars for Donchian midpoint
    distance_pips: float = 10.0  # pips from mid to place stop-entry
    initial_sl_pips: float = 10.0
    trail_activation_pips: float = 2.0
    trail_distance_pips: float = 2.0
    trail_step_pips: float = 2.0
    pending_expiry_bars: int = 1  # cancel armed OCO after N bars with no fill
    max_holding_bars: int = 240
    cooldown_bars: int = 0


@dataclass
class Trade:
    direction: str            # 'BUY' | 'SELL'
    entry_ts: pd.Timestamp
    entry: float
    initial_sl: float
    contracts: int
    exit_ts: Optional[pd.Timestamp] = None
    exit_price: Optional[float] = None
    peak: Optional[float] = None
    current_sl: Optional[float] = None
    trailing: bool = False
    reason: str = ""
    gross_pnl: float = 0.0
    fee: float = 0.0
    net_pnl: float = 0.0
    bars_held: int = 0


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def load_ticks(ticks_dir: Path = TICKS_DIR) -> pd.DataFrame:
    files = sorted(ticks_dir.glob("XAUTUSD_*.csv"))
    if not files:
        raise FileNotFoundError(f"No tick CSVs in {ticks_dir}")
    dfs = []
    for f in files:
        df = pd.read_csv(f, parse_dates=["ts_utc"])
        dfs.append(df)
    df = pd.concat(dfs, ignore_index=True)
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True)
    df = df.sort_values("ts_utc").reset_index(drop=True)
    df["mid"] = (df["bid"] + df["ask"]) / 2
    return df


def build_m1_bars(ticks: pd.DataFrame) -> pd.DataFrame:
    """Resample ticks to M1 OHLC using mid price."""
    t = ticks.set_index("ts_utc")
    ohlc = t["mid"].resample("1min").ohlc().dropna()
    ohlc.columns = ["open", "high", "low", "close"]
    ohlc = ohlc.reset_index()
    ohlc = ohlc.rename(columns={"ts_utc": "ts"})
    return ohlc


# ---------------------------------------------------------------------------
# Strategy helpers
# ---------------------------------------------------------------------------

def donchian_mid(bars: pd.DataFrame, idx: int, n: int) -> Optional[float]:
    """(Donchian high + low) / 2 over last n bars ending at idx (inclusive)."""
    start = max(0, idx - n + 1)
    if idx - start + 1 < 2:
        return None
    window = bars.iloc[start : idx + 1]
    return (window["high"].max() + window["low"].min()) / 2.0


def pips_to_price(pips: float) -> float:
    return pips * PIP


def fee_rt(contracts: int) -> float:
    """Round-trip taker fee for given contract count."""
    return contracts * TAKER_FEE * 2


# ---------------------------------------------------------------------------
# Core simulation
# ---------------------------------------------------------------------------

def run_backtest(ticks: pd.DataFrame, bars: pd.DataFrame, cfg: BtConfig) -> list[Trade]:
    trades: list[Trade] = []

    # Index ticks by bar minute for fast slicing
    ticks = ticks.copy()
    ticks["bar_min"] = ticks["ts_utc"].dt.floor("1min")

    state = "WAITING"   # WAITING | PENDING | ACTIVE
    armed_bar_idx: int = -1
    buy_stop: float = 0.0
    sell_stop: float = 0.0
    active_trade: Optional[Trade] = None
    cooldown_remaining: int = 0

    for bar_idx in range(cfg.midpoint_bars, len(bars)):
        bar = bars.iloc[bar_idx]
        bar_ts = bar["ts"]
        next_bar_ts = bars.iloc[bar_idx + 1]["ts"] if bar_idx + 1 < len(bars) else None

        # Ticks in this bar
        bar_ticks = ticks[ticks["bar_min"] == bar_ts]

        if state == "ACTIVE":
            assert active_trade is not None
            t = active_trade
            closed = False

            for _, tick in bar_ticks.iterrows():
                price = tick["mid"]

                # Update peak
                if t.direction == "BUY":
                    if price > (t.peak or t.entry):
                        t.peak = price
                        # Activate / ratchet trail
                        if (t.peak - t.entry) >= pips_to_price(cfg.trail_activation_pips):
                            new_sl = t.peak - pips_to_price(cfg.trail_distance_pips)
                            if new_sl > t.current_sl:
                                t.current_sl = new_sl
                                t.trailing = True
                    # Check SL hit
                    if price <= t.current_sl:
                        t.exit_ts = tick["ts_utc"]
                        t.exit_price = t.current_sl
                        t.reason = "TRAIL" if t.trailing else "SL"
                        closed = True
                        break
                else:  # SELL
                    if price < (t.peak or t.entry):
                        t.peak = price
                        if (t.entry - t.peak) >= pips_to_price(cfg.trail_activation_pips):
                            new_sl = t.peak + pips_to_price(cfg.trail_distance_pips)
                            if new_sl < t.current_sl:
                                t.current_sl = new_sl
                                t.trailing = True
                    if price >= t.current_sl:
                        t.exit_ts = tick["ts_utc"]
                        t.exit_price = t.current_sl
                        t.reason = "TRAIL" if t.trailing else "SL"
                        closed = True
                        break

            t.bars_held += 1
            if not closed and t.bars_held >= cfg.max_holding_bars:
                t.exit_ts = bar_ts
                t.exit_price = bar["close"]
                t.reason = "TIMEOUT"
                closed = True

            if closed:
                t = active_trade
                if t.direction == "BUY":
                    t.gross_pnl = (t.exit_price - t.entry) * t.contracts * CONTRACT_OZ
                else:
                    t.gross_pnl = (t.entry - t.exit_price) * t.contracts * CONTRACT_OZ
                t.fee = fee_rt(t.contracts)
                t.net_pnl = t.gross_pnl - t.fee
                trades.append(t)
                active_trade = None
                state = "WAITING"
                cooldown_remaining = cfg.cooldown_bars

        elif state == "PENDING":
            # Check if OCO expired
            bars_since_armed = bar_idx - armed_bar_idx
            if bars_since_armed > cfg.pending_expiry_bars:
                state = "WAITING"
            else:
                # Watch ticks for fill
                for _, tick in bar_ticks.iterrows():
                    ask = tick["ask"]
                    bid = tick["bid"]
                    if ask >= buy_stop:
                        # BUY fill
                        entry = buy_stop
                        sl = entry - pips_to_price(cfg.initial_sl_pips)
                        active_trade = Trade(
                            direction="BUY", entry_ts=tick["ts_utc"],
                            entry=entry, initial_sl=sl, current_sl=sl,
                            peak=entry, contracts=cfg.contracts,
                        )
                        state = "ACTIVE"
                        break
                    elif bid <= sell_stop:
                        # SELL fill
                        entry = sell_stop
                        sl = entry + pips_to_price(cfg.initial_sl_pips)
                        active_trade = Trade(
                            direction="SELL", entry_ts=tick["ts_utc"],
                            entry=entry, initial_sl=sl, current_sl=sl,
                            peak=entry, contracts=cfg.contracts,
                        )
                        state = "ACTIVE"
                        break

        if state == "WAITING":
            if cooldown_remaining > 0:
                cooldown_remaining -= 1
                continue
            # Arm OCO on bar close
            mid = donchian_mid(bars, bar_idx, cfg.midpoint_bars)
            if mid is None:
                continue
            buy_stop  = mid + pips_to_price(cfg.distance_pips)
            sell_stop = mid - pips_to_price(cfg.distance_pips)
            armed_bar_idx = bar_idx
            state = "PENDING"

    return trades


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def report(trades: list[Trade], cfg: BtConfig, ticks: pd.DataFrame) -> dict:
    if not trades:
        return {"error": "no trades"}

    df = pd.DataFrame([{
        "direction": t.direction,
        "entry_ts": t.entry_ts,
        "exit_ts": t.exit_ts,
        "entry": t.entry,
        "exit": t.exit_price,
        "reason": t.reason,
        "bars": t.bars_held,
        "trailing": t.trailing,
        "gross_pnl": t.gross_pnl,
        "fee": t.fee,
        "net_pnl": t.net_pnl,
    } for t in trades])

    n = len(df)
    wins = df[df["net_pnl"] > 0]
    losses = df[df["net_pnl"] <= 0]

    gross_wins = wins["gross_pnl"].sum()
    gross_loss = losses["gross_pnl"].sum()
    total_fees = df["fee"].sum()
    total_net  = df["net_pnl"].sum()

    pf = gross_wins / abs(gross_loss) if gross_loss != 0 else float("inf")
    pf_net = wins["net_pnl"].sum() / abs(losses["net_pnl"].sum()) if len(losses) > 0 else float("inf")

    # Data duration in hours
    duration_h = (ticks["ts_utc"].max() - ticks["ts_utc"].min()).total_seconds() / 3600
    trades_per_h = n / duration_h if duration_h > 0 else 0

    # Direction breakdown
    buy_trades  = df[df["direction"] == "BUY"]
    sell_trades = df[df["direction"] == "SELL"]

    # Reason breakdown
    reason_pnl = df.groupby("reason")["net_pnl"].agg(["count", "sum", "mean"])

    r = {
        "contracts":          cfg.contracts,
        "params":             f"dist={cfg.distance_pips}p  sl={cfg.initial_sl_pips}p  trail_act={cfg.trail_activation_pips}p  trail_dist={cfg.trail_distance_pips}p",
        "data_hours":         round(duration_h, 2),
        "total_ticks":        len(ticks),
        "total_trades":       n,
        "trades_per_hour":    round(trades_per_h, 1),
        "win_rate_pct":       round(len(wins) / n * 100, 1),
        "avg_win_net":        round(wins["net_pnl"].mean(), 4) if len(wins) else 0,
        "avg_loss_net":       round(losses["net_pnl"].mean(), 4) if len(losses) else 0,
        "profit_factor_gross": round(pf, 3),
        "profit_factor_net":   round(pf_net, 3),
        "total_gross_pnl":    round(df["gross_pnl"].sum(), 4),
        "total_fees":         round(total_fees, 4),
        "total_net_pnl":      round(total_net, 4),
        "fee_per_trade":      round(fee_rt(cfg.contracts), 5),
        "max_loss_per_trade": round(cfg.initial_sl_pips * PIP * cfg.contracts * CONTRACT_OZ, 4),
        "fee_pct_of_max_loss": round(fee_rt(cfg.contracts) / (cfg.initial_sl_pips * PIP * cfg.contracts * CONTRACT_OZ) * 100, 1),
        "reason_breakdown":   reason_pnl.to_dict(),
        "direction_buy_net":  round(buy_trades["net_pnl"].sum(), 4),
        "direction_sell_net": round(sell_trades["net_pnl"].sum(), 4),
        "trade_df":           df,
    }

    # Annualised projection (from actual hourly rate)
    r["proj_daily_usd"]   = round(total_net / duration_h * 24, 2)
    r["proj_daily_inr"]   = round(r["proj_daily_usd"] * 84, 0)  # ~₹84 per $1

    return r


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def print_report(r: dict, label: str = "") -> None:
    sep = "=" * 65
    print(f"\n{sep}")
    print(f"  {label or r['params']}")
    print(f"  contracts={r['contracts']}  fee/trade=${r['fee_per_trade']:.4f}")
    print(sep)
    print(f"  Data: {r['data_hours']}h  |  {r['total_ticks']:,} ticks  |  {r['total_trades']} trades  ({r['trades_per_hour']}/h)")
    print(f"  Win rate:         {r['win_rate_pct']}%")
    print(f"  Avg win (net):    ${r['avg_win_net']:.4f}")
    print(f"  Avg loss (net):   ${r['avg_loss_net']:.4f}")
    print(f"  Profit factor:    {r['profit_factor_gross']:.3f} gross  /  {r['profit_factor_net']:.3f} net")
    print(f"  Gross PnL:        ${r['total_gross_pnl']:.4f}")
    print(f"  Total fees:       -${r['total_fees']:.4f}")
    print(f"  NET PnL:          ${r['total_net_pnl']:.4f}  ({r['data_hours']}h)")
    print(f"  Fee/max-loss:     {r['fee_pct_of_max_loss']}%  (lower is better)")
    print(f"  → Proj daily:     ${r['proj_daily_usd']:.2f}  /  ₹{r['proj_daily_inr']:.0f}")
    print()
    print("  Exit reasons:")
    for reason, row in r["reason_breakdown"]["count"].items():
        cnt = int(r["reason_breakdown"]["count"][reason])
        pnl = r["reason_breakdown"]["sum"][reason]
        print(f"    {reason:<12}: {cnt:>4} trades  net=${pnl:+.4f}")
    print(f"  Direction: BUY net=${r['direction_buy_net']:.4f}  SELL net=${r['direction_sell_net']:.4f}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--contracts",  type=int,   default=0,    help="0 = run preset matrix")
    ap.add_argument("--distance",   type=float, default=10.0, help="pips from mid to stop-entry")
    ap.add_argument("--sl",         type=float, default=10.0, help="initial SL pips")
    ap.add_argument("--trail-act",  type=float, default=2.0,  help="trail activation pips")
    ap.add_argument("--trail-dist", type=float, default=2.0,  help="trail distance pips")
    ap.add_argument("--mid-bars",   type=int,   default=20,   help="Donchian midpoint bars")
    ap.add_argument("--verbose",    action="store_true")
    args = ap.parse_args()

    print("Loading tick data …")
    ticks = load_ticks()
    bars  = build_m1_bars(ticks)
    print(f"  {len(ticks):,} ticks  ->  {len(bars)} M1 bars  "
          f"({ticks['ts_utc'].min().strftime('%Y-%m-%d %H:%M')} UTC "
          f"-> {ticks['ts_utc'].max().strftime('%Y-%m-%d %H:%M')} UTC)")

    if args.contracts > 0:
        # Single run
        cfg = BtConfig(
            contracts=args.contracts,
            distance_pips=args.distance,
            initial_sl_pips=args.sl,
            trail_activation_pips=args.trail_act,
            trail_distance_pips=args.trail_dist,
            midpoint_bars=args.mid_bars,
        )
        trades = run_backtest(ticks, bars, cfg)
        r = report(trades, cfg, ticks)
        print_report(r, label=f"Custom  contracts={args.contracts}")
        if args.verbose and "trade_df" in r:
            print("\n  Trade log:")
            print(r["trade_df"].to_string(index=False))
        return

    # ---- Parameter matrix ------------------------------------------------
    print("\nRunning parameter matrix …\n")

    matrix = [
        # label,            contracts, dist, sl,  act, dist_trail
        ("MT5-clone 100c",   100,  10, 10, 2, 2),
        ("MT5-clone 1000c",  1000, 10, 10, 2, 2),
        ("MT5-clone 5000c",  5000, 10, 10, 2, 2),
        ("Medium 100c",      100,  20, 20, 5, 5),
        ("Medium 1000c",     1000, 20, 20, 5, 5),
        ("Medium 5000c",     5000, 20, 20, 5, 5),
        ("Wide 100c",        100,  30, 30, 8, 8),
        ("Wide 1000c",       1000, 30, 30, 8, 8),
        ("Wide 5000c",       5000, 30, 30, 8, 8),
        ("UltraWide 1000c",  1000, 50, 50,15,15),
    ]

    results = []
    for label, contracts, dist, sl, act, tdist in matrix:
        cfg = BtConfig(
            contracts=contracts,
            distance_pips=dist,
            initial_sl_pips=sl,
            trail_activation_pips=act,
            trail_distance_pips=tdist,
            midpoint_bars=20,
        )
        trades = run_backtest(ticks, bars, cfg)
        if trades:
            r = report(trades, cfg, ticks)
            print_report(r, label=label)
            results.append((label, r))
        else:
            print(f"\n  [{label}] — 0 trades (params too wide for this data window)")

    # Summary table
    print("\n" + "=" * 95)
    print(f"  {'Config':<22} {'Trades':>7} {'WinRate':>8} {'PF-net':>8} {'NetPnL':>10} {'Proj/day':>10} {'Proj/day INR':>14}")
    print("  " + "-" * 91)
    for label, r in results:
        star = " ★" if r["total_net_pnl"] > 0 and r["profit_factor_net"] > 1.1 else ""
        print(f"  {label:<22} {r['total_trades']:>7} {r['win_rate_pct']:>7}% {r['profit_factor_net']:>8.3f} "
              f"  ${r['total_net_pnl']:>8.2f}  ${r['proj_daily_usd']:>8.2f}  ₹{r['proj_daily_inr']:>10.0f}{star}")
    print()


if __name__ == "__main__":
    main()
