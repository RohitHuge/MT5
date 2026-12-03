"""Live OCO paper-trading probe for Delta XAUTUSD. Places NO orders.

Runs the same state machine as experts/oco/OcoStrategy.mqh against a live price
feed and logs what it *would* have done. This validates wiring, breach detection,
sibling cancellation and the trail -- with zero risk and no API key.

Two price sources:
  --source rest   production REST polling (real prices, needs no auth)  [default]
  --source ws     testnet websocket (works where prod WS is blocked, synthetic)

Examples:
    python scripts/delta_oco_paper.py --minutes 10
    python scripts/delta_oco_paper.py --minutes 60 --source ws
    python scripts/delta_oco_paper.py --minutes 10 --sl 20 --trail 15 --act 10
"""
from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

INR = 85.7
PROD_REST = "https://api.india.delta.exchange"
TESTNET_WS = "wss://socket-ind.testnet.deltaex.org"
CONTRACT_VALUE = 0.001
PIP = 0.10          # one "pip" here = 10 ticks of $0.01, i.e. $0.10 on XAUTUSD


# ────────────────────────────── price feed ──────────────────────────────

@dataclass
class Tick:
    ts: int          # unix seconds
    bid: float
    ask: float

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2.0

    @property
    def spread(self) -> float:
        return self.ask - self.bid


def rest_tick(symbol: str) -> Tick | None:
    """One public ticker read. No credentials required."""
    url = f"{PROD_REST}/v2/tickers/{symbol}"
    try:
        with urllib.request.urlopen(url, timeout=8) as r:
            d = json.loads(r.read().decode())["result"]
        q = d.get("quotes") or {}
        bid = float(q.get("best_bid") or 0)
        ask = float(q.get("best_ask") or 0)
        if bid <= 0 or ask <= 0:
            mark = float(d.get("mark_price") or 0)
            spot = float(d.get("spot_price") or 0)
            bid = ask = mark or spot
        ts = int(d.get("timestamp", 0))
        if ts > 10**15:      # microseconds
            ts //= 1_000_000
        elif ts > 10**12:    # milliseconds
            ts //= 1_000
        return Tick(ts or int(time.time()), bid, ask)
    except Exception:
        return None


# ────────────────────────────── strategy ──────────────────────────────

@dataclass
class Config:
    distance: float = 100.0     # price units ($1.00 when pip=0.10, 10 pips)
    initial_sl: float = 100.0
    trail_activation: float = 20.0
    trail_distance: float = 200.0
    trail_step: float = 20.0
    pending_expiry_bars: int = 1
    cooldown_bars: int = 0
    contracts: int = 38


@dataclass
class PaperTrade:
    direction: str
    entry: float
    initial_sl: float
    current_sl: float
    peak: float
    opened_at: int
    lots: int
    trailed: bool = False
    exit_price: float = 0.0
    exit_at: int = 0
    reason: str = ""
    gross: float = 0.0
    fees: float = 0.0
    net: float = 0.0


class PaperOco:
    """Mirrors OcoStrategy.mqh: WAITING → PENDING → ACTIVE → CLOSED."""

    def __init__(self, cfg: Config, log=print):
        self.cfg = cfg
        self.log = log
        self.state = "WAITING"
        self.ref = 0.0
        self.buy_level = self.sell_level = 0.0
        self.levels_set_at_minute = 0
        self.trade: PaperTrade | None = None
        self.closed: list[PaperTrade] = []
        self.cycles = 0
        self.expired = 0
        self.cooldown_until_minute = 0
        self.bar_open_minute = 0
        self.bar_open_price = 0.0
        self.bar_close_price = 0.0

    # --- bar tracking -------------------------------------------------
    def on_tick(self, t: Tick) -> None:
        minute = t.ts // 60

        # first tick ever
        if self.bar_open_minute == 0:
            self.bar_open_minute = minute
            self.bar_open_price = t.mid
            self.bar_close_price = t.mid
            self.log(f"[{self._hms(t.ts)}] feed up  mid={t.mid:.2f} "
                     f"spread=${t.spread:.2f}")
            return

        # new minute -> close the bar and run bar logic
        if minute != self.bar_open_minute:
            self.bar_close_price = t.mid
            self._on_new_bar(t)
            self.bar_open_minute = minute
            self.bar_open_price = t.mid
            self.bar_close_price = t.mid

        if self.state == "PENDING":
            self._check_pending(t)
        elif self.state == "ACTIVE":
            self._manage(t)

    def _on_new_bar(self, t: Tick) -> None:
        minute = t.ts // 60

        if self.state == "CLOSED":
            self.state = "WAITING"

        # pending pair expires after N bars
        if self.state == "PENDING" and \
           minute >= self.levels_set_at_minute + self.cfg.pending_expiry_bars:
            self.expired += 1
            self.log(f"[{self._hms(t.ts)}] EXPIRED   pair {self.buy_level:.2f}/"
                     f"{self.sell_level:.2f} never triggered")
            self.state = "WAITING"

        if self.state != "WAITING":
            return
        if minute < self.cooldown_until_minute:
            return

        self._arm(t)

    def _arm(self, t: Tick) -> None:
        self.ref = self.bar_close_price
        self.buy_level = round(self.ref + self.cfg.distance, 2)
        self.sell_level = round(self.ref - self.cfg.distance, 2)
        self.levels_set_at_minute = t.ts // 60
        self.cycles += 1
        self.state = "PENDING"
        self.log(f"[{self._hms(t.ts)}] ARM #{self.cycles}  ref={self.ref:.2f}  "
                 f"BUY>{self.buy_level:.2f} (SL {self.buy_level-self.cfg.initial_sl:.2f})  "
                 f"SELL<{self.sell_level:.2f} (SL {self.sell_level+self.cfg.initial_sl:.2f})")

    def _check_pending(self, t: Tick) -> None:
        buy_hit = t.ask >= self.buy_level
        sell_hit = t.bid <= self.sell_level
        if not buy_hit and not sell_hit:
            return

        # conservative: if both, take the SELL (matches MQL5/oco.py)
        direction = "SELL" if sell_hit else "BUY"
        entry = self.sell_level if direction == "SELL" else self.buy_level
        sl = entry + self.cfg.initial_sl if direction == "SELL" \
            else entry - self.cfg.initial_sl
        self.trade = PaperTrade(direction=direction, entry=entry, initial_sl=sl,
                                current_sl=sl, peak=entry, opened_at=t.ts,
                                lots=self.cfg.contracts)
        self.state = "ACTIVE"
        other = "BUY" if direction == "SELL" else "SELL"
        self.log(f"[{self._hms(t.ts)}] FILL {direction} @ {entry:.2f}  "
                 f"SL {sl:.2f}  |  sibling {other} level cancelled")

    def _manage(self, t: Tick) -> None:
        tr = self.trade
        assert tr is not None
        cfg = self.cfg

        # 1) exit against the CURRENT stop first (conservative)
        if tr.direction == "BUY" and t.bid <= tr.current_sl:
            self._close(t, tr.current_sl, "SL")
            return
        if tr.direction == "SELL" and t.ask >= tr.current_sl:
            self._close(t, tr.current_sl, "SL")
            return

        # 2) update extreme, then ratchet
        if tr.direction == "BUY":
            if t.bid > tr.peak:
                tr.peak = t.bid
            profit = tr.peak - tr.entry
            if profit >= cfg.trail_activation:
                cand = tr.peak - cfg.trail_distance
                if cand > tr.current_sl + cfg.trail_step:
                    old = tr.current_sl
                    tr.current_sl = round(cand, 2)
                    tr.trailed = True
                    self.log(f"[{self._hms(t.ts)}] TRAIL {old:.2f} -> {tr.current_sl:.2f} "
                             f"(peak {tr.peak:.2f})")
        else:
            if t.ask < tr.peak:
                tr.peak = t.ask
            profit = tr.entry - tr.peak
            if profit >= cfg.trail_activation:
                cand = tr.peak + cfg.trail_distance
                if cand < tr.current_sl - cfg.trail_step:
                    old = tr.current_sl
                    tr.current_sl = round(cand, 2)
                    tr.trailed = True
                    self.log(f"[{self._hms(t.ts)}] TRAIL {old:.2f} -> {tr.current_sl:.2f} "
                             f"(lowest {tr.peak:.2f})")

    def _close(self, t: Tick, price: float, reason: str) -> None:
        tr = self.trade
        assert tr is not None
        units = tr.lots * CONTRACT_VALUE
        sign = 1.0 if tr.direction == "BUY" else -1.0
        tr.exit_price = price
        tr.exit_at = t.ts
        tr.reason = reason
        tr.gross = (price - tr.entry) * sign * units
        tr.fees = (tr.lots * CONTRACT_VALUE * tr.entry * 0.0001) + \
                  (tr.lots * CONTRACT_VALUE * price * 0.0001)
        tr.net = tr.gross - tr.fees
        self.closed.append(tr)
        self.state = "CLOSED"
        self.cooldown_until_minute = t.ts // 60 + self.cfg.cooldown_bars
        self.log(f"[{self._hms(t.ts)}] CLOSE {tr.direction} @ {price:.2f}  "
                 f"{reason}  trailed={tr.trailed}  "
                 f"gross=${tr.gross:+.3f} fees=${tr.fees:.3f} net=${tr.net:+.3f}")
        self.trade = None

    @staticmethod
    def _hms(ts: int) -> str:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%H:%M:%S")

    # --- reporting ----------------------------------------------------
    def summary(self, started: int, width: float, height: float) -> str:
        lines = []
        lines.append("")
        lines.append("=" * 68)
        lines.append(" PAPER RUN SUMMARY  (no orders were sent)")
        lines.append("=" * 68)
        mins = max(0.01, (time.time() - started) / 60)
        lines.append(f" duration          {mins:.1f} min")
        lines.append(f" feed              {width:.0f} ticks, spread ${height:.3f} avg")
        lines.append(f" cycles armed      {self.cycles}")
        lines.append(f" expired untriggered {self.expired}")
        lines.append(f" trades filled     {len(self.closed)}")
        if self.closed:
            nets = [t.net for t in self.closed]
            wins = [n for n in nets if n > 0]
            losses = [n for n in nets if n <= 0]
            pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) else None
            lines.append(f" net               ${sum(nets):+.3f}  (Rs {sum(nets)*INR:+.1f})")
            lines.append(f" win rate          {100*len(wins)/len(nets):.1f}%")
            if pf:
                lines.append(f" profit factor     {pf:.2f}")
            lines.append(f" avg win/loss      "
                         f"${(sum(wins)/len(wins)) if wins else 0:+.3f} / "
                         f"${(sum(losses)/len(losses)) if losses else 0:+.3f}")
            lines.append(f" trailed           {sum(1 for t in self.closed if t.trailed)}"
                         f"/{len(self.closed)}")
        lines.append("=" * 68)
        return "\n".join(lines)


# ────────────────────────────── runner ──────────────────────────────

async def run_ws(minutes: float, symbol: str, engine: PaperOco,
                 stats: dict) -> None:
    import websockets
    sub = {"type": "subscribe",
           "payload": {"channels": [{"name": "v2/ticker", "symbols": [symbol]}]}}
    deadline = time.time() + minutes * 60
    async with websockets.connect(TESTNET_WS, open_timeout=20) as ws:
        await ws.send(json.dumps(sub))
        engine.log(f"connected to {TESTNET_WS} (testnet, synthetic prices)")
        while time.time() < deadline:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=15)
            except asyncio.TimeoutError:
                engine.log("no tick for 15s (feed idle)")
                continue
            msg = json.loads(raw)
            if msg.get("type") == "subscriptions":
                continue
            d = msg.get("c") or msg
            q = d.get("quotes") or {}
            try:
                bid = float(q.get("best_bid"))
                ask = float(q.get("best_ask"))
            except (TypeError, ValueError):
                continue
            ts = int(d.get("timestamp", 0))
            if ts > 10**15:
                ts //= 1_000_000
            elif ts > 10**12:
                ts //= 1_000
            tick = Tick(ts or int(time.time()), bid, ask)
            stats["n"] += 1
            stats["spread"] += tick.spread
            engine.on_tick(tick)


def run_rest(minutes: float, symbol: str, engine: PaperOco, stats: dict,
             poll: float) -> None:
    deadline = time.time() + minutes * 60
    engine.log(f"polling {PROD_REST}/v2/tickers/{symbol} every {poll}s (production)")
    while time.time() < deadline:
        t = rest_tick(symbol)
        if t:
            stats["n"] += 1
            stats["spread"] += t.spread
            engine.on_tick(t)
        else:
            engine.log("tick fetch failed (retrying)")
        time.sleep(poll)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--symbol", default="XAUTUSD")
    p.add_argument("--minutes", type=float, default=10.0)
    p.add_argument("--source", choices=("rest", "ws"), default="rest")
    p.add_argument("--poll", type=float, default=1.0, help="REST poll seconds")
    p.add_argument("--distance-pips", type=float, default=10.0)
    p.add_argument("--sl-pips", type=float, default=20.0)
    p.add_argument("--act-pips", type=float, default=10.0)
    p.add_argument("--trail-pips", type=float, default=15.0)
    p.add_argument("--step-pips", type=float, default=5.0)
    p.add_argument("--contracts", type=int, default=38)
    p.add_argument("--cooldown", type=int, default=0)
    args = p.parse_args()

    cfg = Config(
        distance=args.distance_pips * PIP,
        initial_sl=args.sl_pips * PIP,
        trail_activation=args.act_pips * PIP,
        trail_distance=args.trail_pips * PIP,
        trail_step=args.step_pips * PIP,
        cooldown_bars=args.cooldown,
        contracts=args.contracts,
    )

    print(f"\nOCO PAPER  {args.symbol}  {args.minutes:.0f} min  source={args.source}")
    print(f"pips   distance={args.distance_pips} sl={args.sl_pips} "
          f"act={args.act_pips} trail={args.trail_pips} step={args.step_pips}")
    print(f"prices distance=${cfg.distance:.2f} sl=${cfg.initial_sl:.2f} "
          f"act=${cfg.trail_activation:.2f} trail=${cfg.trail_distance:.2f} "
          f"step=${cfg.trail_step:.2f}  contracts={cfg.contracts}")
    print("-" * 68)

    engine = PaperOco(cfg)
    stats = {"n": 0, "spread": 0.0}
    started = time.time()

    try:
        if args.source == "ws":
            asyncio.run(run_ws(args.minutes, args.symbol, engine, stats))
        else:
            run_rest(args.minutes, args.symbol, engine, stats, args.poll)
    except KeyboardInterrupt:
        print("\ninterrupted")

    if engine.trade:
        print(f"\n!! still OPEN at end: {engine.trade.direction} "
              f"@ {engine.trade.entry:.2f} SL {engine.trade.current_sl:.2f}")

    avg_spread = stats["spread"] / stats["n"] if stats["n"] else 0.0
    print(engine.summary(started, stats["n"], avg_spread))

    out = Path("runs") / f"paper_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({
        "args": vars(args),
        "ticks": stats["n"],
        "avg_spread": avg_spread,
        "cycles": engine.cycles,
        "expired": engine.expired,
        "closed": [t.__dict__ for t in engine.closed],
    }, indent=2))
    print(f"saved {out}")


if __name__ == "__main__":
    main()
