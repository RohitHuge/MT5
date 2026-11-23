#!/usr/bin/env python3
"""Independent Python replay of the OCO strategy, for verification.

Fetches M1 bars from the EA, replays the exact state machine from
OcoStrategy.mqh, and writes trades so they can be diffed against the
MQL5 Strategy Tester output on the same bars.

The point is to prove (or disprove) that the MQL5 implementation does what
it claims. This file intentionally shares no code with the EA.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

POINT = 0.01
PIP = 0.10          # pip_points(10) * POINT
CONTRACT = 100.0


# ─────────────────────────────────────────────────────────────────────────────
# Market data
# ─────────────────────────────────────────────────────────────────────────────

def fetch_bars(ea: str, count: int) -> list[dict]:
    import urllib.request
    url = f"{ea}/candles?symbol=XAUUSD&timeframe=M1&count={count}&start=1"
    with urllib.request.urlopen(url, timeout=60) as resp:
        raw = json.loads(resp.read())
    bars = []
    for b in raw:
        ts = datetime.strptime(b["timestamp"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        bars.append({
            "time": ts,
            "open": float(b["open"]),
            "high": float(b["high"]),
            "low": float(b["low"]),
            "close": float(b["close"]),
            "spread": int(b["spread"]),
        })
    bars.sort(key=lambda x: x["time"])
    return bars


# ─────────────────────────────────────────────────────────────────────────────
# Strategy (mirrors OcoStrategy.mqh)
# ─────────────────────────────────────────────────────────────────────────────

class Cfg:
    def __init__(self, **kw):
        self.distance_pips = 10.0
        self.initial_sl_pips = 80.0
        self.trail_activation_pips = 30.0
        self.trail_distance_pips = 20.0
        self.trail_step_pips = 5.0
        self.max_holding_bars = 240
        self.cooldown_bars = 5
        self.pending_expiry_bars = 60
        self.session_filter = 1        # 0 all, 1 london+ny, 2 ny, 3 london, 4 off
        self.hard_tp_pips = 0.0
        self.lots = 0.01
        self.max_spread_points = 0
        for k, v in kw.items():
            setattr(self, k, v)


def in_session(ts: datetime, mode: int) -> bool:
    if mode == 0:
        return True
    if mode == 4:
        return False
    h = ts.hour                       # server is GMT+0
    london = 7 <= h < 16
    ny = 12 <= h < 21
    if mode == 1:
        return london or ny
    if mode == 2:
        return ny
    if mode == 3:
        return london
    return False


def simulate(bars: list[dict], cfg: Cfg, verbose: bool = False) -> list[dict]:
    """Bar-by-bar replay using MT5's M1-OHLC tick order: Open, High, Low, Close.

    That matches the tester's "M1 OHLC" model, so numbers are comparable.
    """
    trades: list[dict] = []
    n = len(bars)
    i = 5
    cooldown_until = 0

    while i < n - 1:
        if i < cooldown_until:
            i += 1
            continue
        if not in_session(bars[i]["time"], cfg.session_filter):
            i += 1
            continue

        ref = bars[i - 1]["close"]
        spread_px = bars[i - 1]["spread"] * POINT
        if cfg.max_spread_points and bars[i - 1]["spread"] > cfg.max_spread_points:
            i += 1
            continue

        dist = cfg.distance_pips * PIP
        buy_stop = ref + dist + spread_px
        sell_stop = ref - dist
        buy_sl = buy_stop - cfg.initial_sl_pips * PIP
        sell_sl = sell_stop + cfg.initial_sl_pips * PIP
        buy_tp = buy_stop + cfg.hard_tp_pips * PIP if cfg.hard_tp_pips > 0 else 0.0
        sell_tp = sell_stop - cfg.hard_tp_pips * PIP if cfg.hard_tp_pips > 0 else 0.0

        # --- wait for a trigger -------------------------------------------
        direction = None
        entry = 0.0
        entry_idx = -1
        sl = 0.0
        tp = 0.0
        for j in range(i, min(i + cfg.pending_expiry_bars, n)):
            bar = bars[j]
            buy_hit = bar["high"] >= buy_stop
            sell_hit = bar["low"] <= sell_stop
            if not buy_hit and not sell_hit:
                continue
            # O -> H -> L -> C : the upper level is reached before the lower one
            if buy_hit:
                direction, entry, entry_idx, sl, tp = "BUY", buy_stop, j, buy_sl, buy_tp
                if bar["open"] >= buy_stop:
                    entry = bar["open"]
            else:
                direction, entry, entry_idx, sl, tp = "SELL", sell_stop, j, sell_sl, sell_tp
                if bar["open"] <= sell_stop:
                    entry = bar["open"]
            break

        if direction is None:
            i = min(i + cfg.pending_expiry_bars, n)
            cooldown_until = i
            continue

        # --- manage the position ------------------------------------------
        peak = entry
        cur_sl = sl
        exit_price = None
        exit_reason = ""
        bars_held = 0
        ends_at = 0

        for k in range(entry_idx, min(entry_idx + cfg.max_holding_bars, n)):
            bar = bars[k]
            ticks = [bar["open"], bar["high"], bar["low"], bar["close"]]

            for t_i, px in enumerate(ticks):
                if direction == "BUY":
                    if px > peak:
                        peak = px
                    profit_pips = (px - entry) / PIP
                else:
                    if px < peak:
                        peak = px
                    profit_pips = (entry - px) / PIP

                # hard TP first (broker fills a limit at the price)
                if tp > 0.0:
                    if direction == "BUY" and px >= tp:
                        exit_price, exit_reason = tp, "TP"
                        break
                    if direction == "SELL" and px <= tp:
                        exit_price, exit_reason = tp, "TP"
                        break

                # trailing stop
                if profit_pips >= cfg.trail_activation_pips:
                    if direction == "BUY":
                        cand = peak - cfg.trail_distance_pips * PIP
                        if cand > cur_sl + cfg.trail_step_pips * PIP:
                            cur_sl = cand
                    else:
                        cand = peak + cfg.trail_distance_pips * PIP
                        if cand < cur_sl - cfg.trail_step_pips * PIP:
                            cur_sl = cand

                # stop-loss hit (broker side)
                if direction == "BUY" and px <= cur_sl:
                    exit_price, exit_reason = cur_sl, "SL"
                    break
                if direction == "SELL" and px >= cur_sl:
                    exit_price, exit_reason = cur_sl, "SL"
                    break

            if exit_price is not None:
                bars_held = k - entry_idx
                ends_at = k
                break

        if exit_price is None:
            ends_at = min(entry_idx + cfg.max_holding_bars - 1, n - 1)
            exit_price = bars[ends_at]["close"]
            exit_reason = "TIMEOUT"
            bars_held = ends_at - entry_idx

        sign = 1.0 if direction == "BUY" else -1.0
        pnl = (exit_price - entry) * sign * CONTRACT * cfg.lots

        trades.append({
            "opened_at": bars[entry_idx]["time"].strftime("%Y.%m.%d %H:%M:%S"),
            "closed_at": bars[ends_at]["time"].strftime("%Y.%m.%d %H:%M:%S"),
            "direction": direction,
            "entry": round(entry, 2),
            "initial_sl": round(sl, 2),
            "final_sl": round(cur_sl, 2),
            "peak": round(peak, 2),
            "exit": round(exit_price, 2),
            "reason": exit_reason,
            "lots": cfg.lots,
            "profit": round(pnl, 2),
            "bars_held": bars_held,
        })

        cooldown_until = ends_at + cfg.cooldown_bars
        i = ends_at + 1

    return trades


# ─────────────────────────────────────────────────────────────────────────────
# Reporting
# ─────────────────────────────────────────────────────────────────────────────

def summarise(trades: list[dict]) -> dict:
    pnl = [t["profit"] for t in trades]
    wins = [p for p in pnl if p > 0]
    losses = [p for p in pnl if p < 0]
    gw = sum(wins)
    gl = abs(sum(losses))
    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(100 * len(wins) / len(trades), 1) if trades else 0.0,
        "net": round(sum(pnl), 2),
        "gross_win": round(gw, 2),
        "gross_loss": round(gl, 2),
        "profit_factor": round(gw / gl, 3) if gl else None,
        "avg_win": round(gw / len(wins), 2) if wins else 0.0,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "trailed": sum(1 for t in trades if abs(t["final_sl"] - t["initial_sl"]) > 0.01),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ea", default="http://127.0.0.1:8002")
    ap.add_argument("--count", type=int, default=5000)
    ap.add_argument("--day", default=None, help="filter output to YYYY-MM-DD")
    ap.add_argument("--out", default="/tmp/verify/py_trades.csv")
    ap.add_argument("--bars-out", default="/tmp/verify/bars.json")
    ap.add_argument("--distance", type=float, default=10.0)
    ap.add_argument("--sl", type=float, default=80.0)
    ap.add_argument("--act", type=float, default=30.0)
    ap.add_argument("--dist", type=float, default=20.0)
    ap.add_argument("--step", type=float, default=5.0)
    ap.add_argument("--session", type=int, default=1)
    args = ap.parse_args()

    Path("/tmp/verify").mkdir(parents=True, exist_ok=True)

    bars = fetch_bars(args.ea, args.count)
    if not bars:
        raise SystemExit("no bars returned by the EA")
    Path(args.bars_out).write_text(json.dumps([
        {"t": b["time"].isoformat(), "o": b["open"], "h": b["high"],
         "l": b["low"], "c": b["close"], "s": b["spread"]} for b in bars
    ], indent=0))

    print(f"bars: {len(bars)}  {bars[0]['time']} .. {bars[-1]['time']}")

    cfg = Cfg(distance_pips=args.distance, initial_sl_pips=args.sl,
              trail_activation_pips=args.act, trail_distance_pips=args.dist,
              trail_step_pips=args.step, session_filter=args.session)

    trades = simulate(bars, cfg)

    if args.day:
        trades = [t for t in trades if t["opened_at"].startswith(args.day.replace("-", "."))]

    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(trades[0].keys()) if trades else ["empty"])
        w.writeheader()
        w.writerows(trades)

    print(json.dumps(summarise(trades), indent=2))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
