"""Live OCO on Delta TESTNET. Real orders, tiny size, hard safety limits.

Wires the proven primitives:
  entry   market_order + bracket_stop_loss_price  (stops only exist inside a bracket)
  correct read the fill, then PUT the stop to fill +/- initial_sl
  trail   PUT /v2/orders {id, product_id, size, stop_price}
  exit    the exchange stop fires it; we reconcile the position going flat

Prices come from the TESTNET book so the levels we trigger on match what fills.

    python scripts/delta_live_testnet.py --minutes 15
    python scripts/delta_live_testnet.py --minutes 15 --dry-run
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
import time
import urllib.request
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.delta.client import DeltaClient, DeltaError
from experiments.delta.config import load_settings

INR = 85.7
PIP = 0.10
CONTRACT_VALUE = 0.001
FEE_PER_CONTRACT_SIDE = 0.00038706   # taker commission observed on testnet


def unwrap(x: Any) -> Any:
    if isinstance(x, dict) and "result" in x:
        return x["result"]
    return x


def as_list(x: Any) -> list[dict]:
    if isinstance(x, list):
        return [r for r in x if isinstance(r, dict)]
    if isinstance(x, dict):
        r = x.get("result")
        if isinstance(r, list):
            return [i for i in r if isinstance(i, dict)]
        if isinstance(r, dict):
            return [r]
        if "size" in x:
            return [x]
    return []


@dataclass
class Cfg:
    distance: float = 1.00
    initial_sl: float = 2.00
    trail_activation: float = 1.00
    trail_distance: float = 1.50
    trail_step: float = 0.50
    contracts: int = 38
    pending_expiry_bars: int = 1
    cooldown_bars: int = 0
    max_daily_loss_usd: float = 1.00


@dataclass
class Trade:
    direction: str
    entry: float
    initial_sl: float
    current_sl: float
    peak: float
    contracts: int
    order_id: int = 0
    stop_id: int = 0
    opened_at: int = 0
    exit_price: float = 0.0
    exit_at: int = 0
    reason: str = ""
    pnl: float = 0.0
    trailed: bool = False


class LiveOco:
    def __init__(self, cfg: Cfg, client: DeltaClient, pid: int, log):
        self.cfg = cfg
        self.c = client
        self.pid = pid
        self.log = log
        self.state = "WAITING"
        self.ref = 0.0
        self.buy_level = self.sell_level = 0.0
        self.level_minute = 0
        self.trade: Trade | None = None
        self.closed: list[Trade] = []
        self.cycles = 0
        self.expired = 0
        self.cooldown_minute = 0
        self.bar_minute = 0
        self.bar_close = 0.0
        self.last_mid = 0.0
        self.heartbeat = 0
        self.realised = 0.0
        self.abort_reason = ""

    # ── broker helpers ────────────────────────────────────────────────
    def _position_size(self) -> int:
        try:
            rows = as_list(self.c.positions(product_id=self.pid))
            return sum(int(float(r.get("size") or 0)) for r in rows)
        except DeltaError:
            return -999          # unknown -> callers treat as dangerous

    def _stop_order(self) -> dict | None:
        try:
            for o in as_list(self.c.open_orders(product_id=self.pid)):
                if o.get("stop_price"):
                    return o
        except DeltaError:
            pass
        return None

    def _place(self, body: dict) -> dict:
        return unwrap(self.c.place_order(body))

    def _set_stop(self, stop_id: int, price: float) -> bool:
        try:
            self.c._request("PUT", "/v2/orders",
                            body={"id": stop_id, "product_id": self.pid,
                                  "size": self.cfg.contracts,
                                  "stop_price": f"{price:.2f}"}, signed=True)
            return True
        except DeltaError as exc:
            self.log(f"    !! stop update failed: {exc}")
            return False

    # ── bar handling ──────────────────────────────────────────────────
    def on_tick(self, ts: int, bid: float, ask: float) -> None:
        minute = ts // 60
        mid = (bid + ask) / 2.0

        if self.abort_reason:
            return

        if self.bar_minute == 0:
            self.bar_minute = minute
            self.bar_close = mid
            self.last_mid = mid
            self.log(f"[{self._hms(ts)}] feed {mid:.2f}  spread ${ask-bid:.2f}")
            return

        if minute != self.bar_minute:
            # last_mid is the final price of the bar that just closed
            self.bar_close = self.last_mid
            self._on_new_bar(ts)
            self.bar_minute = minute

        self.last_mid = mid

        if self.state == "PENDING":
            self._check_breach(ts, bid, ask)
        elif self.state == "ACTIVE":
            self._manage(ts, bid, ask)

    def _check_breach(self, ts: int, bid: float, ask: float) -> None:
        """A pending pair is two resting stop orders - either leg can fire."""
        if self.state != "PENDING":
            return
        self.heartbeat += 1
        if self.heartbeat % 60 == 0:
            self.log(f"[{self._hms(ts)}] watching {bid:.2f}/{ask:.2f} "
                     f"BUY>{self.buy_level:.2f} SELL<{self.sell_level:.2f}")
        if ask >= self.buy_level:
            self._enter(ts, "buy", self.buy_level, bid, ask)
        elif bid <= self.sell_level:
            self._enter(ts, "sell", self.sell_level, bid, ask)

    def _on_new_bar(self, ts: int) -> None:
        minute = ts // 60
        if self.state == "CLOSED":
            self.state = "WAITING"

        if self.state == "PENDING" and minute >= self.level_minute + self.cfg.pending_expiry_bars:
            self.expired += 1
            self.log(f"[{self._hms(ts)}] EXPIRED pair {self.buy_level:.2f}/{self.sell_level:.2f}")
            self.state = "WAITING"

        if self.state != "WAITING":
            return
        if minute < self.cooldown_minute:
            return
        if self.realised <= -self.cfg.max_daily_loss_usd:
            self.abort_reason = f"daily loss limit hit (${self.realised:.3f})"
            return

        self.ref = self.bar_close
        self.buy_level = round(self.ref + self.cfg.distance, 2)
        self.sell_level = round(self.ref - self.cfg.distance, 2)
        self.level_minute = minute
        self.cycles += 1
        self.state = "PENDING"
        self.log(f"[{self._hms(ts)}] ARM #{self.cycles} ref={self.ref:.2f} "
                 f"BUY>{self.buy_level:.2f} SELL<{self.sell_level:.2f}")

    # ── entry ─────────────────────────────────────────────────────────
    def _enter(self, ts: int, side: str, level: float, bid: float, ask: float) -> None:
        cfg = self.cfg
        guess = ask if side == "buy" else bid
        wide = round(guess - 20.0 if side == "buy" else guess + 20.0, 2)
        self.log(f"[{self._hms(ts)}] ENTER {side.upper()} @ ~{level:.2f} "
                 f"(market, bracket {wide:.2f})")
        try:
            r = self._place({"product_id": self.pid, "size": cfg.contracts,
                             "side": side, "order_type": "market_order",
                             "bracket_stop_loss_price": f"{wide:.2f}"})
        except DeltaError as exc:
            self.log(f"    entry rejected: {exc}")
            self.state = "WAITING"
            return

        fill = float(r.get("average_fill_price") or 0)
        if fill <= 0:
            self.log("    no fill price returned; checking position")
            time.sleep(1.5)
            if self._position_size() <= 0:
                self.state = "WAITING"
                return
            fill = guess

        sl = round(fill - cfg.initial_sl if side == "buy" else fill + cfg.initial_sl, 2)
        self.trade = Trade(direction=side.upper(), entry=fill, initial_sl=sl,
                           current_sl=sl, peak=fill, contracts=cfg.contracts,
                           order_id=int(r.get("id") or 0), opened_at=ts)

        # correct the bracket stop to the exact distance from the real fill
        time.sleep(1.5)
        stop = self._stop_order()
        if stop:
            self.trade.stop_id = int(stop["id"])
            if self._set_stop(self.trade.stop_id, sl):
                self.log(f"    filled {fill:.2f}  stop set {sl:.2f} "
                         f"(slippage {fill-level:+.2f})")
        else:
            self.log("    !! NO STOP ORDER FOUND - closing immediately")
            self._flatten()
            self.trade = None
            self.state = "WAITING"
            return

        self.state = "ACTIVE"

    # ── manage ────────────────────────────────────────────────────────
    def _manage(self, ts: int, bid: float, ask: float) -> None:
        tr = self.trade
        if tr is None:
            self.state = "WAITING"
            return

        size = self._position_size()
        if size == 0:
            self._reconcile_close(ts)
            return
        if size < 0:                      # unknown state
            return

        cfg = self.cfg
        if tr.direction == "BUY":
            if bid > tr.peak:
                tr.peak = bid
            profit = tr.peak - tr.entry
            if profit >= cfg.trail_activation:
                cand = round(tr.peak - cfg.trail_distance, 2)
                if cand > tr.current_sl + cfg.trail_step:
                    if self._set_stop(tr.stop_id, cand):
                        self.log(f"[{self._hms(ts)}] TRAIL {tr.current_sl:.2f} -> {cand:.2f} "
                                 f"(peak {tr.peak:.2f})")
                        tr.current_sl, tr.trailed = cand, True
        else:
            if ask < tr.peak:
                tr.peak = ask
            profit = tr.entry - tr.peak
            if profit >= cfg.trail_activation:
                cand = round(tr.peak + cfg.trail_distance, 2)
                if cand < tr.current_sl - cfg.trail_step:
                    if self._set_stop(tr.stop_id, cand):
                        self.log(f"[{self._hms(ts)}] TRAIL {tr.current_sl:.2f} -> {cand:.2f} "
                                 f"(lowest {tr.peak:.2f})")
                        tr.current_sl, tr.trailed = cand, True

    def _reconcile_close(self, ts: int, reason: str = "STOP") -> None:
        tr = self.trade
        assert tr is not None
        # A closed leg stops out at its own price, so fall back to the stop.
        exit_price = tr.current_sl
        exit_side = "sell" if tr.direction == "BUY" else "buy"
        try:
            # fills come back newest-first; the exit is the latest opposite-side fill
            for f in as_list(self.c.fills(product_id=self.pid)):
                p = float(f.get("price") or 0)
                if p and str(f.get("side", "")).lower() == exit_side:
                    exit_price = p
                    break
        except DeltaError:
            pass
        sign = 1.0 if tr.direction == "BUY" else -1.0
        gross = (exit_price - tr.entry) * sign * tr.contracts * CONTRACT_VALUE
        fees = FEE_PER_CONTRACT_SIDE * tr.contracts * 2   # entry + exit
        pnl = gross - fees
        tr.exit_price, tr.exit_at, tr.reason = exit_price, ts, reason
        tr.pnl = pnl
        self.closed.append(tr)
        self.realised += pnl
        self.trade = None
        self.state = "CLOSED"
        self.cooldown_minute = ts // 60 + self.cfg.cooldown_bars
        self.log(f"[{self._hms(ts)}] CLOSED @ {exit_price:.2f}  "
                 f"pnl ${pnl:+.4f} (Rs {pnl*INR:+.2f})  "
                 f"total ${self.realised:+.4f}")

    def _flatten(self) -> None:
        try:
            size = self._position_size()
            if size > 0:
                self._place({"product_id": self.pid, "size": abs(size),
                             "side": "sell", "order_type": "market_order",
                             "reduce_only": True})
        except DeltaError as exc:
            self.log(f"    flatten failed: {exc}")
        try:
            self.c.cancel_all(product_id=self.pid)
        except DeltaError:
            pass

    @staticmethod
    def _hms(ts: int) -> str:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%H:%M:%S")


def testnet_tick(base: str, symbol: str) -> tuple[int, float, float] | None:
    try:
        with urllib.request.urlopen(f"{base}/v2/tickers/{symbol}", timeout=8) as r:
            d = json.loads(r.read().decode())["result"]
        q = d.get("quotes") or {}
        bid = float(q.get("best_bid") or 0)
        ask = float(q.get("best_ask") or 0)
        if bid <= 0 or ask <= 0:
            bid = ask = float(d.get("mark_price") or 0)
        ts = int(d.get("timestamp", 0))
        if ts > 10**15:
            ts //= 1_000_000
        elif ts > 10**12:
            ts //= 1_000
        return (ts or int(time.time())), bid, ask
    except Exception:
        return None


def acquire_lock(port: int = 45999):
    """Single-instance guard.

    Two engines running at once share one exchange account: the second one sees
    the first one's position and every entry fails with
    `bracket_order_position_exists`, while both keep trailing the same stop.
    Binding a local port is a mutex that the OS releases on process death.
    """
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
        sock.listen(1)
    except OSError:
        return None
    return sock


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=15.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--distance-pips", type=float, default=10)
    ap.add_argument("--sl-pips", type=float, default=20)
    ap.add_argument("--act-pips", type=float, default=10)
    ap.add_argument("--trail-pips", type=float, default=15)
    ap.add_argument("--step-pips", type=float, default=5)
    ap.add_argument("--contracts", type=int, default=38)
    ap.add_argument("--max-loss", type=float, default=1.00)
    ap.add_argument("--expiry-bars", type=int, default=60,
                    help="bars a pending pair stays live (EA default 60)")
    ap.add_argument("--cooldown-bars", type=int, default=5,
                    help="bars to wait after a close (EA default 5)")
    args = ap.parse_args()

    s = load_settings()
    if s.env != "testnet":
        sys.exit(f"refusing: env={s.env}, this only trades testnet")

    cfg = Cfg(distance=args.distance_pips * PIP, initial_sl=args.sl_pips * PIP,
              trail_activation=args.act_pips * PIP,
              trail_distance=args.trail_pips * PIP,
              trail_step=args.step_pips * PIP, contracts=args.contracts,
              pending_expiry_bars=args.expiry_bars,
              cooldown_bars=args.cooldown_bars,
              max_daily_loss_usd=args.max_loss)

    c = DeltaClient(s.api_key, s.api_secret, s.rest_url)
    off = c.sync_clock(s.symbol)
    print(f"clock offset vs Delta: {off:+.2f}s")
    prod = unwrap(c.product(s.symbol))
    pid = prod["id"]

    print(f"\nLIVE OCO (TESTNET)  {args.minutes:.0f} min  product {pid}")
    print(f"distance=${cfg.distance:.2f} sl=${cfg.initial_sl:.2f} "
          f"act=${cfg.trail_activation:.2f} trail=${cfg.trail_distance:.2f} "
          f"step=${cfg.trail_step:.2f} contracts={cfg.contracts}")
    print(f"max loss ${cfg.max_daily_loss_usd:.2f}")
    print("-" * 68)

    start_size = 0
    for row in as_list(c.balances()):
        if row.get("asset_symbol") == "USD":
            start_size = float(row["balance"])
    print(f"balance before: ${start_size:.5f}")

    if start_size <= 0:
        sys.exit("no USD balance")

    if args.dry_run:
        print("dry-run: not trading")
        return

    lock = acquire_lock()
    if lock is None:
        sys.exit("another live engine is already running (port 45999 held)")

    log_path = Path("runs") / f"live_{datetime.now():%Y%m%d_%H%M%S}.log"
    log_path.parent.mkdir(exist_ok=True)
    log_fh = log_path.open("w", encoding="utf-8", buffering=1)

    def log(msg: str) -> None:
        print(msg, flush=True)
        log_fh.write(msg + "\n")

    engine = LiveOco(cfg, c, pid, log)
    deadline = time.time() + args.minutes * 60
    ticks = 0
    spreads: list[float] = []

    try:
        fails = 0
        while time.time() < deadline and not engine.abort_reason:
            t = testnet_tick(s.rest_url, s.symbol)
            if t:
                fails = 0
                ts, bid, ask = t
                ticks += 1
                spreads.append(ask - bid)
                engine.on_tick(ts, bid, ask)
            else:
                fails += 1
                if fails % 10 == 0:
                    log(f"tick fetch failing ({fails} in a row)")
                if fails >= 60:
                    engine.abort_reason = f"feed dead: {fails} consecutive failures"
                    break
            time.sleep(1)
    except KeyboardInterrupt:
        log("\ninterrupted")
    except Exception as exc:
        log(f"\n!! loop aborted: {type(exc).__name__}: {exc}")
    finally:
        # Never leave the account exposed, whatever path we exit by.
        log("\nshutting down: flattening any position")
        engine._flatten()
        # An open trade closed here still happened - record it, or the summary
        # under-reports and the net figure disagrees with the balance.
        if engine.trade is not None:
            time.sleep(1)
            try:
                engine._reconcile_close(int(time.time()), reason="SHUTDOWN")
            except Exception as exc:
                log(f"could not record shutdown trade: {exc}")

    bal_after = start_size
    try:
        for row in as_list(c.balances()):
            if row.get("asset_symbol") == "USD":
                bal_after = float(row["balance"])
    except DeltaError as exc:
        log(f"balance re-read failed: {exc}")

    log("\n" + "=" * 68)
    log(" LIVE TESTNET SUMMARY")
    log("=" * 68)
    log(f" ticks            {ticks}")
    if spreads:
        log(f" avg spread       ${sum(spreads)/len(spreads):.3f} "
            f"(min ${min(spreads):.2f} max ${max(spreads):.2f})")
    log(f" cycles armed     {engine.cycles}")
    log(f" expired          {engine.expired}")
    log(f" trades closed    {len(engine.closed)}")
    if engine.closed:
        nets = [t.pnl for t in engine.closed]
        wins = [n for n in nets if n > 0]
        log(f" net realised     ${sum(nets):+.4f} (Rs {sum(nets)*INR:+.2f})")
        log(f" win/loss         {len(wins)}/{len(nets)-len(wins)}")
        log(f" trailed          {sum(1 for t in engine.closed if t.trailed)}"
            f"/{len(engine.closed)}")
    log(f" balance before   ${start_size:.5f}")
    log(f" balance after    ${bal_after:.5f}")
    log(f" delta            ${bal_after-start_size:+.5f}")
    if engine.abort_reason:
        log(f" ABORT            {engine.abort_reason}")
    log("=" * 68)

    for tr in engine.closed:
        log(f"  {tr.direction:4s} {tr.entry:9.2f} -> {tr.exit_price:9.2f}  "
            f"sl {tr.initial_sl:8.2f}->{tr.current_sl:8.2f}  "
            f"peak {tr.peak:9.2f}  pnl ${tr.pnl:+.4f}"
            f"{'  [TRAILED]' if tr.trailed else ''}")

    out = Path("runs") / f"live_testnet_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({
        "args": vars(args), "ticks": ticks,
        "avg_spread": (sum(spreads)/len(spreads)) if spreads else None,
        "cycles": engine.cycles, "expired": engine.expired,
        "closed": [asdict(t) for t in engine.closed],
        "abort": engine.abort_reason,
        "balance_before": start_size, "balance_after": bal_after,
    }, indent=2))
    log(f"saved {out}")
    log(f"log   {log_path}")
    log_fh.close()


if __name__ == "__main__":
    main()
