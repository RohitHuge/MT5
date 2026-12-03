"""Continuous tick logger for XAUTUSD on Delta Exchange.

Subscribes to the production WebSocket (public — no API key needed) and
writes every bid/ask update to a daily rotating CSV file.

Output: analysis/delta_ticks/XAUTUSD_YYYY-MM-DD.csv
Columns: ts_utc, bid, ask, mark_price, spot_price

Run detached so it survives terminal close:

    $p = Start-Process -FilePath "python" `
         -ArgumentList "-u","scripts\\delta_tick_logger.py" `
         -RedirectStandardOutput "runs\\tick_logger.out" `
         -RedirectStandardError  "runs\\tick_logger.err" `
         -WindowStyle Hidden -PassThru
    "PID=$($p.Id)"

Watch progress:
    Get-Content analysis\\delta_ticks\\XAUTUSD_$(Get-Date -f yyyy-MM-dd).csv -Tail 5

Stop it:
    Stop-Process -Id <PID>
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import websockets

# ------------------------------------------------------------------
# Config
# ------------------------------------------------------------------

PROD_WS       = "wss://socket.india.delta.exchange"
TESTNET_WS    = "wss://socket-ind.testnet.deltaex.org"
SYMBOL        = "XAUTUSD"
OUT_DIR       = Path(__file__).resolve().parents[1] / "analysis" / "delta_ticks"
RECONNECT_S   = 5       # seconds to wait before reconnecting after a drop
HEARTBEAT_S   = 30      # print a status line every N ticks
CSV_COLS      = ["ts_utc", "bid", "ask", "mark_price", "spot_price"]


# ------------------------------------------------------------------
# Tick parser  — Delta v2/ticker message shape
#
# The payload nests price info at two levels depending on message type.
# Real-world shapes observed:
#   msg["c"]["best_bid"] / msg["c"]["best_ask"]          (compact update)
#   msg["quotes"]["best_bid"] / msg["quotes"]["best_ask"] (full ticker)
#   msg["mark_price"], msg["spot_price"]
# ------------------------------------------------------------------

def _parse_tick(msg: dict) -> dict | None:
    """Extract (ts_utc, bid, ask, mark_price, spot_price) or None if unparseable."""
    # Timestamp — Delta sends microseconds or milliseconds
    ts_raw = msg.get("timestamp") or msg.get("ts") or 0
    if ts_raw > 10**15:
        ts_raw //= 1_000_000      # microseconds -> seconds
    elif ts_raw > 10**12:
        ts_raw //= 1_000          # milliseconds -> seconds
    if ts_raw <= 0:
        return None
    ts_utc = datetime.fromtimestamp(ts_raw, tz=timezone.utc).isoformat()

    # Bid / ask — try compact payload first, then top-level quotes
    compact = msg.get("c") or {}
    quotes  = msg.get("quotes") or compact

    bid = _f(quotes.get("best_bid") or compact.get("best_bid") or msg.get("best_bid"))
    ask = _f(quotes.get("best_ask") or compact.get("best_ask") or msg.get("best_ask"))

    if bid is None or ask is None:
        return None

    mark  = _f(msg.get("mark_price")  or compact.get("mark_price"))
    spot  = _f(msg.get("spot_price")  or compact.get("spot_price"))

    return {
        "ts_utc":      ts_utc,
        "bid":         bid,
        "ask":         ask,
        "mark_price":  mark or "",
        "spot_price":  spot or "",
    }


def _f(v) -> float | None:
    try:
        return float(v) if v not in (None, "", "null") else None
    except (ValueError, TypeError):
        return None


# ------------------------------------------------------------------
# File writer with daily rotation
# ------------------------------------------------------------------

class DailyCSV:
    def __init__(self, out_dir: Path, symbol: str) -> None:
        self._out_dir = out_dir
        self._symbol  = symbol
        self._date    = ""
        self._fh      = None
        self._writer  = None
        self._path    = None

    def _today(self) -> str:
        return datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")

    def write(self, row: dict) -> None:
        today = self._today()
        if today != self._date:
            self._rotate(today)
        self._writer.writerow([row[c] for c in CSV_COLS])
        self._fh.flush()

    def _rotate(self, date: str) -> None:
        if self._fh:
            self._fh.close()
        self._date = date
        self._path = self._out_dir / f"{self._symbol}_{date}.csv"
        new_file   = not self._path.exists()
        self._fh   = open(self._path, "a", newline="", encoding="utf-8", buffering=1)
        self._writer = csv.writer(self._fh)
        if new_file:
            self._writer.writerow(CSV_COLS)
        print(f"[logger] writing -> {self._path}", flush=True)

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None

    @property
    def path(self) -> Path | None:
        return self._path


# ------------------------------------------------------------------
# Main loop
# ------------------------------------------------------------------

async def run(ws_url: str, symbol: str, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_out = DailyCSV(out_dir, symbol)
    total   = 0
    session = 0

    subscribe = {
        "type": "subscribe",
        "payload": {"channels": [{"name": "v2/ticker", "symbols": [symbol]}]},
    }

    while True:
        session += 1
        print(f"[logger] connecting  session={session}  url={ws_url}", flush=True)
        try:
            async with websockets.connect(ws_url, open_timeout=15,
                                          ping_interval=20, ping_timeout=10) as ws:
                await ws.send(json.dumps(subscribe))
                print(f"[logger] subscribed  {symbol}", flush=True)

                async for raw in ws:
                    try:
                        msg = json.loads(raw)
                    except ValueError:
                        continue

                    if msg.get("type") == "subscriptions":
                        continue                        # ack message, skip

                    tick = _parse_tick(msg)
                    if tick is None:
                        continue

                    csv_out.write(tick)
                    total += 1

                    if total % HEARTBEAT_S == 0:
                        print(
                            f"[logger] ticks={total:,}  "
                            f"last bid={tick['bid']}  ask={tick['ask']}  "
                            f"ts={tick['ts_utc'][11:19]} UTC",
                            flush=True,
                        )

        except (websockets.ConnectionClosed,
                websockets.WebSocketException,
                OSError) as exc:
            print(f"[logger] disconnected: {exc}  reconnecting in {RECONNECT_S}s",
                  flush=True)
        except Exception as exc:
            print(f"[logger] unexpected error: {exc}  reconnecting in {RECONNECT_S}s",
                  flush=True)

        csv_out.close()
        await asyncio.sleep(RECONNECT_S)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env",    choices=["prod", "testnet"], default="prod",
                    help="prod = real prices (default). testnet = synthetic book.")
    ap.add_argument("--symbol", default=SYMBOL)
    ap.add_argument("--out",    default=str(OUT_DIR),
                    help="directory to write CSV files into")
    args = ap.parse_args()

    ws_url = TESTNET_WS if args.env == "testnet" else PROD_WS
    out    = Path(args.out)

    print(f"[logger] env={args.env}  symbol={args.symbol}  out={out}", flush=True)
    print(f"[logger] ws={ws_url}", flush=True)
    print(f"[logger] press Ctrl-C to stop", flush=True)

    # clean shutdown on SIGINT / SIGTERM
    loop = asyncio.new_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, loop.stop)
        except NotImplementedError:
            pass   # Windows doesn't support add_signal_handler for all signals

    try:
        loop.run_until_complete(run(ws_url, args.symbol.upper(), out))
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        loop.close()
        print("[logger] stopped.", flush=True)


if __name__ == "__main__":
    main()
