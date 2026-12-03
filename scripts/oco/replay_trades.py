"""Replay the OCO strategy on recorded ticks.

PURPOSE
  1. Verify the replay is faithful: with the live configuration it must
     reproduce the bot's actual trades (same entries, same exits).
  2. Only once faithful, use it to evaluate the two candidate features
     (momentum entry filter, stall exit) on the same ticks.

MODEL (mirrors experts/oco/OcoStrategy.mqh)
  - reference = live mid (reference_method 5) at arm time
  - buy stop  = ref + distance, sell stop = ref - distance
  - whichever side is touched first fills; sibling is cancelled
  - fill price is the stop price (no slippage: keeps entry comparable)
  - initial SL fixed at entry -/+ initial_sl; trailing armed once profit
    reaches trail_activation, then SL = extreme -/+ trail_distance, only
    ratcheting in the profitable direction and only by >= trail_step
  - pair expires after pending_expiry_bars * 60 s if neither side fills
  - after a close: cooldown, then re-arm immediately (arm_on_close)
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

PIP = 0.10  # pip_points(10) * _Point(0.01)


@dataclass
class Cfg:
    lots: float = 0.05
    distance: float = 10.0     # pips
    initial_sl: float = 10.0   # pips
    trail_act: float = 2.0     # pips
    trail_dist: float = 2.0    # pips
    trail_step: float = 2.0    # pips
    cooldown_s: int = 0
    expiry_s: int = 60
    # v2 features (off by default so the replay matches the live bot)
    momentum_filter: bool = False
    momentum_window_s: int = 30
    momentum_min_pips: float = 5.0
    momentum_max_chop_pips: float = 20.0
    stall_exit_s: int = 0
    stall_exit_pct: float = 40.0


def load_ticks(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    df["ts"] = pd.to_datetime(df["ts"], utc=True, format="mixed")
    df = df.sort_values("ts").reset_index(drop=True)
    df["mid"] = (df["bid"] + df["ask"]) / 2.0
    df["t"] = (df["ts"].astype("int64") // 10**9).astype("int64")
    return df


def momentum_bias(df: pd.DataFrame, i: int, cfg: Cfg) -> int:
    """Bias from the ticks strictly before index i."""
    if not cfg.momentum_filter:
        return 0
    t_now = df["t"].iat[i]
    window = df[(df["t"] >= t_now - cfg.momentum_window_s) & (df["t"] < t_now)]
    if len(window) < 5:
        return 0
    net = (df["mid"].iat[i] - window["mid"].iat[0]) / PIP
    rng = (window["mid"].max() - window["mid"].min()) / PIP
    if abs(net) < cfg.momentum_min_pips:
        return 0
    if rng > cfg.momentum_max_chop_pips:
        return 0
    return 1 if net > 0 else -1


def run(df: pd.DataFrame, cfg: Cfg, end_ts: int) -> pd.DataFrame:
    t = df["t"].to_numpy()
    bid = df["bid"].to_numpy()
    ask = df["ask"].to_numpy()
    mid = df["mid"].to_numpy()
    n = len(df)

    trades: list[dict] = []
    i = 0
    next_arm_t = t[0]

    while i < n:
        if t[i] < next_arm_t:
            i += 1
            continue

        bias = momentum_bias(df, i, cfg)
        if cfg.momentum_filter and bias == 0:
            next_arm_t = t[i] + 2
            i += 1
            continue

        ref = mid[i]
        buy_px = ref + cfg.distance * PIP
        sell_px = ref - cfg.distance * PIP
        do_buy = (not cfg.momentum_filter) or bias == 1
        do_sell = (not cfg.momentum_filter) or bias == -1

        expiry = t[i] + cfg.expiry_s
        j = i + 1
        side = None
        while j < n and t[j] <= expiry:
            if do_buy and ask[j] >= buy_px:
                side = "BUY"
                break
            if do_sell and bid[j] <= sell_px:
                side = "SELL"
                break
            j += 1

        if side is None:
            next_arm_t = expiry + 1
            i = j
            continue

        entry = buy_px if side == "BUY" else sell_px
        sl = entry - cfg.initial_sl * PIP if side == "BUY" else entry + cfg.initial_sl * PIP
        peak = entry
        trough = entry
        trail_set = False
        exit_px = None
        exit_t = None
        exit_reason = None
        opened_t = t[j]
        armed_trail = False

        k = j
        while k < n:
            if side == "BUY":
                if bid[k] > peak:
                    peak = bid[k]
                profit = (peak - entry) / PIP
                if profit >= cfg.trail_act:
                    armed_trail = True
                if armed_trail:
                    cand = peak - cfg.trail_dist * PIP
                    if cand > sl + cfg.trail_step * PIP:
                        sl = cand
                        trail_set = True
                if bid[k] <= sl:
                    exit_px, exit_t, exit_reason = sl, t[k], "SL"
                    break
            else:
                if ask[k] < trough:
                    trough = ask[k]
                profit = (entry - trough) / PIP
                if profit >= cfg.trail_act:
                    armed_trail = True
                if armed_trail:
                    cand = trough + cfg.trail_dist * PIP
                    if cand < sl - cfg.trail_step * PIP:
                        sl = cand
                        trail_set = True
                if ask[k] >= sl:
                    exit_px, exit_t, exit_reason = sl, t[k], "SL"
                    break

            # v2: cut a loser that is going nowhere
            if cfg.stall_exit_s > 0:
                elapsed = t[k] - opened_t
                pips_now = ((bid[k] - entry) if side == "BUY" else (entry - ask[k])) / PIP
                if (elapsed >= cfg.stall_exit_s and pips_now < 0
                        and pips_now > -cfg.initial_sl * cfg.stall_exit_pct / 100.0):
                    exit_px = bid[k] if side == "BUY" else ask[k]
                    exit_t, exit_reason = t[k], "STALL"
                    break
            k += 1

        if exit_px is None:
            break

        sign = 1 if side == "BUY" else -1
        pnl = (exit_px - entry) * sign * cfg.lots * 100.0  # 1 lot = 100 oz

        trades.append(
            dict(
                opened_at=df["ts"].iat[j],
                closed_at=pd.to_datetime(exit_t * 10**9, utc=True),
                direction=side, entry=round(entry, 2),
                initial_sl=round(entry - sign * cfg.initial_sl * PIP, 2),
                final_sl=round(sl, 2), exit_price=round(exit_px, 2),
                reason=exit_reason, profit=round(pnl, 2), trailed=trail_set,
            )
        )
        next_arm_t = exit_t + cfg.cooldown_s
        i = k

    return pd.DataFrame(trades)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ticks", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--lots", type=float, default=0.05)
    ap.add_argument("--distance", type=float, default=10.0)
    ap.add_argument("--sl", type=float, default=10.0)
    ap.add_argument("--trail-act", type=float, default=2.0)
    ap.add_argument("--trail-dist", type=float, default=2.0)
    ap.add_argument("--trail-step", type=float, default=2.0)
    ap.add_argument("--expiry", type=int, default=60)
    ap.add_argument("--momentum", action="store_true")
    ap.add_argument("--mom-window", type=int, default=30)
    ap.add_argument("--mom-min", type=float, default=5.0)
    ap.add_argument("--mom-chop", type=float, default=20.0)
    ap.add_argument("--stall", type=int, default=0)
    ap.add_argument("--stall-pct", type=float, default=40.0)
    a = ap.parse_args()

    cfg = Cfg(
        lots=a.lots, distance=a.distance, initial_sl=a.sl,
        trail_act=a.trail_act, trail_dist=a.trail_dist, trail_step=a.trail_step,
        expiry_s=a.expiry, momentum_filter=a.momentum,
        momentum_window_s=a.mom_window, momentum_min_pips=a.mom_min,
        momentum_max_chop_pips=a.mom_chop,
        stall_exit_s=a.stall, stall_exit_pct=a.stall_pct,
    )

    df = load_ticks(Path(a.ticks))
    end_ts = int(df["t"].iat[-1])
    res = run(df, cfg, end_ts)
    res.to_csv(a.out, index=False)

    if len(res) == 0:
        print("no trades")
        return
    p = res["profit"]
    win = p[p > 0]
    los = p[p < 0]
    print(f"ticks        {len(df)}  {df['ts'].iat[0]:%Y-%m-%d %H:%M}..{df['ts'].iat[-1]:%H:%M} UTC")
    print(f"trades       {len(res)}")
    print(f"net          {p.sum():.2f}")
    print(f"win rate     {100*len(win)/len(res):.1f}%")
    print(f"avg win      {win.mean() if len(win) else 0:.2f}")
    print(f"avg loss     {los.mean() if len(los) else 0:.2f}")
    print(f"full stops   {int((p <= -cfg.initial_sl * cfg.lots * 10 * 0.99).sum())}")


if __name__ == "__main__":
    main()
