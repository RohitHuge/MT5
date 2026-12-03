"""Diagnose the Delta WebSocket handshake."""
from __future__ import annotations
import asyncio
import json
import sys
import websockets

URL = "wss://socket.india.delta.exchange"


async def attempt(label, **kwargs):
    try:
        async with websockets.connect(URL, open_timeout=25, **kwargs) as ws:
            sub = {"type": "subscribe",
                   "payload": {"channels": [{"name": "v2/ticker",
                                             "symbols": ["XAUTUSD"]}]}}
            await ws.send(json.dumps(sub))
            raw = await asyncio.wait_for(ws.recv(), timeout=15)
            print(f"[{label}] OK -> {raw[:300]}")
            return True
    except Exception as exc:
        print(f"[{label}] FAIL -> {type(exc).__name__}: {exc}")
        return False


async def main():
    print("websockets", websockets.__version__)
    if await attempt("plain"):
        return
    if await attempt("headers", additional_headers={
        "User-Agent": "Mozilla/5.0", "Origin": "https://www.delta.exchange"}):
        return
    await attempt("no-verify", ssl=None)


asyncio.run(main())
