"""Delta WebSocket listener (public market data only).

Delta's socket expects a subscribe message after connect:

    {"type":"subscribe", "payload":{"channels":[{"name":"v2/ticker","symbols":["XAUTUSD"]}]}}

Usage:
    python -m delta.ws --symbol XAUTUSD --seconds 30
"""
from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

import websockets

from .config import load_settings


async def stream(symbol: str, seconds: float, channel: str, ws_url: str) -> int:
    subscribe = {
        "type": "subscribe",
        "payload": {"channels": [{"name": channel, "symbols": [symbol]}]},
    }
    received = 0

    async with websockets.connect(ws_url, open_timeout=10) as ws:
        await ws.send(json.dumps(subscribe))
        print(f"subscribed: {channel} {symbol}")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds

        while loop.time() < deadline:
            remaining = max(0.1, deadline - loop.time())
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
            except asyncio.TimeoutError:
                break
            received += 1
            try:
                msg: Any = json.loads(raw)
            except ValueError:
                print(f"raw: {raw[:200]}")
                continue
            print(json.dumps(msg)[:400])

    return received


def main() -> None:
    settings = load_settings()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--symbol", default=settings.symbol)
    p.add_argument("--seconds", type=float, default=20.0)
    p.add_argument("--channel", default="v2/ticker")
    p.add_argument("--url", default=settings.ws_url)
    args = p.parse_args()

    print(f"ws url : {args.url}")
    print(f"symbol : {args.symbol}")
    count = asyncio.run(
        stream(args.symbol.upper(), args.seconds, args.channel, args.url)
    )
    print(f"\nmessages received: {count}")


if __name__ == "__main__":
    main()
