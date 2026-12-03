"""Capture a few live Delta ticker messages to learn the payload shape."""
from __future__ import annotations
import asyncio
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import websockets

URL = "wss://socket.india.delta.exchange"
SYMBOL = "XAUTUSD"


async def main() -> None:
    sub = {"type": "subscribe",
           "payload": {"channels": [{"name": "v2/ticker", "symbols": [SYMBOL]}]}}
    async with websockets.connect(URL, open_timeout=10) as ws:
        await ws.send(json.dumps(sub))
        for i in range(6):
            raw = await asyncio.wait_for(ws.recv(), timeout=10)
            print(f"--- msg {i} ---")
            print(raw[:700])


asyncio.run(main())
